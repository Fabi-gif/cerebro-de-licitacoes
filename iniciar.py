"""
Cérebro de Licitações — Central de análise (v8.1)
Roteador inteligente aberto a todos os modelos Gemini disponíveis, sempre priorizando
o modelo de maior potência, com queda automática em caso de sobrecarga/indisponibilidade
e retorno automático ao mais potente assim que possível.
"""
import base64
import hashlib
import json
import math
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import uuid
import webbrowser
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from agents.orchestrator import BrainOrchestrator
from core import privacidade
from core.erros import Aviso, mensagem
from core.aderencia import item_para_revisao
from core.candidatos import opcoes_locais, preencher_opcao_local
from core.database import (
    KitAlterado,
    PREGOES_DIR,
    add_catalog_item,
    add_lesson,
    add_rule,
    create_pregao,
    credencial_gemini,
    delete_catalog_item,
    delete_lesson,
    delete_pregao,
    delete_rule,
    get_all_settings,
    get_pregao,
    init_db,
    list_catalog,
    list_lessons,
    list_pregoes,
    list_rules,
    save_model_priority_list,
    set_setting,
    update_lesson_status,
    update_pregao,
    update_rule_status,
)
from core.export_utils import format_boss_summary_whatsapp
from core.valores import numero
from core.gemini_rest import (
    GeminiEmEspera,
    GeminiRestClient,
    get_models_status_snapshot,
    reset_model_health,
)

init_db()

ALLOWED_EXTS = {".pdf", ".docx", ".xlsx", ".txt", ".csv"}

JOBS: Dict[str, Dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


def _create_job(label: str) -> str:
    jid = uuid.uuid4().hex[:10]
    with JOBS_LOCK:
        JOBS[jid] = {
            "id": jid,
            "status": "running",
            "step": 0,
            "total": 1,
            "message": label,
            "model_used": "",
            "routing_log": "",
            "result": None,
            "error": None,
        }
    return jid


def _update_job(jid: str, **kwargs: Any) -> None:
    with JOBS_LOCK:
        if jid in JOBS:
            JOBS[jid].update(kwargs)


def _save_b64_files(files_payload: List[Dict[str, str]], folder: str) -> List[Dict[str, str]]:
    os.makedirs(folder, exist_ok=True)
    saved_meta: List[Dict[str, str]] = []
    for item in files_payload:
        fname = os.path.basename(item.get("name", "documento.pdf").replace("\\", "/"))
        ext = Path(fname).suffix.lower()
        if ext not in ALLOWED_EXTS | {".zip"}:
            raise Aviso(f"Formato não aceito: {fname}. Use PDF, DOCX, XLSX, TXT, CSV ou ZIP.")
        if Path(fname).is_reserved() or ":" in fname:
            raise Aviso("Nome de anexo inválido no Windows.")
        if os.path.exists(os.path.join(folder, fname)):
            raise Aviso(f"Há dois anexos com o mesmo nome: {fname}. Renomeie um deles.")
        b64_data = item.get("data_b64", "")
        if "," in b64_data:
            b64_data = b64_data.split(",", 1)[1]
        raw = base64.b64decode(b64_data, validate=True)
        if not raw:
            raise Aviso(f"O arquivo {fname} está vazio.")
        ext = Path(fname).suffix.lower()
        dest = os.path.join(folder, fname)
        with open(dest, "wb") as fh:
            fh.write(raw)

        if ext == ".zip":
            ex_dir = os.path.join(folder, Path(fname).stem)
            os.makedirs(ex_dir, exist_ok=True)
            with zipfile.ZipFile(dest, "r") as zf:
                matched = 0
                for member in zf.infolist():
                    relative = Path(member.filename)
                    if relative.suffix.lower() == ".xls":
                        raise Aviso("Converta as planilhas .xls do ZIP para .xlsx antes de importar.")
                    if member.is_dir() or relative.suffix.lower() not in ALLOWED_EXTS or relative.name.startswith("~$"):
                        continue
                    if relative.is_absolute() or relative.drive or ".." in relative.parts or any(":" in part or Path(part).is_reserved() for part in relative.parts):
                        raise Aviso("Nome de arquivo inválido dentro do ZIP.")
                    target = Path(ex_dir) / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, target.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                    matched += 1
                if not matched:
                    raise Aviso(f"{fname} não contém anexos compatíveis.")
            for root_d, _, fns in os.walk(ex_dir):
                for fn in fns:
                    if Path(fn).suffix.lower() in ALLOWED_EXTS and not fn.startswith("~$"):
                        saved_meta.append({"name": fn, "path": os.path.join(root_d, fn)})
        elif ext in ALLOWED_EXTS:
            saved_meta.append({"name": fname, "path": dest})
    return saved_meta


def _create_desktop_shortcut() -> str:
    if platform.system() != "Windows":
        return "Atalho automático disponível apenas no Windows. No Mac/Linux rode: python3 iniciar.py"
    py_exe = sys.executable.replace("'", "''")
    workdir = str(ROOT).replace("'", "''")
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$desk = [Environment]::GetFolderPath('Desktop'); "
        "$lnk = Join-Path $desk 'Cerebro de Licitacoes.lnk'; "
        "$s = $ws.CreateShortcut($lnk); "
        f"$s.TargetPath = '{py_exe}'; "
        "$s.Arguments = 'iniciar.py'; "
        f"$s.WorkingDirectory = '{workdir}'; "
        "$s.Description = 'Cerebro de Licitacoes - Pre-Vendas IA'; "
        "$s.Save();"
    )
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], check=True)
    return "Ícone 'Cerebro de Licitacoes' criado com sucesso na sua Área de Trabalho!"


def _receber_planilha(body, pasta, prefixo):
    nome = Path(body.get("filename") or "").name
    if Path(nome).suffix.lower() != ".xlsx":
        raise Aviso("Selecione uma planilha no formato .xlsx.")
    conteudo = base64.b64decode((body.get("data_b64") or "").split(",")[-1], validate=True)
    if not conteudo:
        raise Aviso("A planilha está vazia.")
    destino = Path(pasta) / f"{prefixo}_{uuid.uuid4().hex}.xlsx"
    with destino.open("xb") as arquivo:
        arquivo.write(conteudo)
    return str(destino)


def _resumo(p):
    campos = ("id", "titulo", "orgao", "numero_pregao", "pregoeiro", "valor_estimado",
              "data_abertura", "prazo_impugnacao", "status", "boss_decision")
    return {**{k: p.get(k) for k in campos}, "tem_kit": bool(p.get("spec_json") and p["spec_json"] != "[]")}


def _enrich_pregao(p: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in p.items() if not k.endswith("_path") and k != "files_json"}
    try:
        arquivos = json.loads(p.get("files_json") or "[]")
        out["files"] = [{"name": str(f.get("name", "")).replace("\\", "/").split("/")[-1]}
                        for f in arquivos if isinstance(f, dict)]
    except (TypeError, ValueError):
        out["files"] = []
    for field in ("triagem_json", "auditoria_json", "kit_json", "spec_json"):
        raw = out.get(field)
        key = field.replace("_json", "")
        if raw:
            try:
                out[key] = json.loads(raw)
            except Exception:
                out[key] = None
        else:
            out[key] = None
    if isinstance(out.get("spec"), list):
        catalogo = list_catalog()
        for idx, it in enumerate(out["spec"]):
            revisado = item_para_revisao(preencher_opcao_local(it, catalogo))
            revisado["opcoes_modelos"] = opcoes_locais(revisado, catalogo)
            out["spec"][idx] = revisado
    out["versao_kit"] = _versao_kit(p)
    out["has_excel"] = bool(p.get("ai_excel_path") and os.path.exists(p["ai_excel_path"]))
    out["whatsapp_summary"] = format_boss_summary_whatsapp(out["triagem"]) if isinstance(out.get("triagem"), dict) else ""
    return out


def _versao_kit(p):
    return hashlib.sha256((p.get("spec_json") or "").encode("utf-8")).hexdigest()


def _public_settings() -> Dict[str, Any]:
    campos = {"api_mode", "auto_model_routing", "model_cooldown_sec", "model_priority_json",
              "last_model_used", "last_routing_log", "default_margin_pct", "auto_title_pattern", "somente_local"}
    settings = {k: v for k, v in get_all_settings().items() if k in campos}
    chave, origem = credencial_gemini()
    settings["has_gemini_key"] = bool(chave)
    settings["origem_chave"] = origem
    settings["chave_no_ambiente"] = bool(os.getenv("GEMINI_API_KEY", "").strip())
    return settings


class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send_bytes(self, status: int, content_type: str, data: bytes, extra_headers: Dict[str, str] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; connect-src 'self'; base-uri 'none'")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", raw)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise Aviso("Envie os campos da operação como um objeto JSON.")
        return data

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if not self._origem_local():
            self._send_json(403, {"error": "Abra o painel pelo endereço local mostrado na janela do Python."})
            return
        try:
            if path in ("/", "/index.html"):
                self._send_bytes(200, "text/html; charset=utf-8", (ROOT / "web" / "index.html").read_bytes())
                return

            if path == "/marca.svg":
                self._send_bytes(200, "image/svg+xml", (ROOT / "web" / "marca.svg").read_bytes())
                return

            if path == "/painel.css":
                self._send_bytes(200, "text/css; charset=utf-8", (ROOT / "web" / "painel.css").read_bytes())
                return

            if path == "/api/state":
                self._send_json(200, {
                    "pregoes": [_resumo(p) for p in list_pregoes()],
                    "rules": list_rules(),
                    "lessons": list_lessons(),
                    "catalog": list_catalog(),
                    "settings": _public_settings(),
                    "models_status": get_models_status_snapshot(),
                    "platform": platform.system(),
                })
                return

            if path.startswith("/api/pregoes/") and path.endswith("/excel"):
                pid = int(path.split("/")[3])
                p = get_pregao(pid)
                if not p or not p.get("ai_excel_path") or not os.path.exists(p["ai_excel_path"]):
                    self._send_json(404, {"error": "Planilha ainda não gerada para este pregão."})
                    return
                fname = os.path.basename(p["ai_excel_path"])
                safe_fname = "".join(c if (c.isascii() and (c.isalnum() or c in "._-")) else "_" for c in fname)
                if not safe_fname.lower().endswith(".xlsx"):
                    safe_fname += ".xlsx"
                with open(p["ai_excel_path"], "rb") as fh:
                    data = fh.read()
                self._send_bytes(
                    200,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    data,
                    {"Content-Disposition": f'attachment; filename="{safe_fname}"'},
                )
                return

            if path.startswith("/api/pregoes/"):
                pid = int(path.split("/")[3])
                p = get_pregao(pid)
                if not p:
                    self._send_json(404, {"error": "Pregão não encontrado."})
                    return
                self._send_json(200, _enrich_pregao(p))
                return

            if path.startswith("/api/jobs/"):
                jid = path.split("/")[3]
                with JOBS_LOCK:
                    job = JOBS.get(jid)
                if not job:
                    self._send_json(404, {"error": "Tarefa não encontrada."})
                    return
                self._send_json(200, job)
                return

            self._send_json(404, {"error": "Rota não encontrada."})
        except (ValueError, zipfile.BadZipFile) as exc:
            self._send_json(400, {"error": mensagem(exc)})
        except Exception as exc:
            self._send_json(500, {"error": mensagem(exc)})

    def _origem_local(self):
        host = self.headers.get("Host", "").lower()
        if host.split(":")[0] not in ("localhost", "127.0.0.1"):
            return False
        origem = self.headers.get("Origin")
        return not origem or origem.lower() == "http://" + host

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if not self._origem_local():
            self._send_json(403, {"error": "Abra o painel pelo endereço local mostrado na janela do Python."})
            return
        if self.headers.get_content_type() != "application/json":
            self._send_json(415, {"error": "O painel espera dados em JSON."})
            return
        try:
            body = self._read_json()

            if path == "/api/privacidade":
                local = body.get("somente_local")
                if not isinstance(local, bool):
                    raise Aviso("Escolha o modo de operação.")
                set_setting("somente_local", "1" if local else "0")
                privacidade.cancelar_pendentes()
                self._send_json(200, {"ok": True, "settings": _public_settings()})
                return

            if path == "/api/confirmar-envio":
                if body.get("confirmado") is not True:
                    raise Aviso("Confirme o envio antes de prosseguir.")
                token = privacidade.confirmar(str(body.get("destino", "")))
                self._send_json(200, {"autorizacao": token})
                return

            if path in {"/api/models/discover", "/api/test-connection"}:
                privacidade.verificar_rede()

            # ---- Settings & Models ----
            if path == "/api/settings":
                if "gemini_api_key" in body:
                    set_setting("gemini_api_key", body["gemini_api_key"])
                    reset_model_health()
                    privacidade.cancelar_pendentes()
                for k in ("api_mode", "auto_model_routing", "model_cooldown_sec", "default_margin_pct", "auto_title_pattern"):
                    if k in body:
                        set_setting(k, str(body[k]).strip())
                self._send_json(200, {
                    "ok": True,
                    "settings": _public_settings(),
                    "models_status": get_models_status_snapshot(),
                })
                return

            if path == "/api/models/discover":
                res = GeminiRestClient().discover_and_rank_models()
                self._send_json(200, {"ok": True, **res})
                return

            if path == "/api/models/save":
                models = body.get("models") or []
                save_model_priority_list(models)
                self._send_json(200, {"ok": True, "models_status": get_models_status_snapshot()})
                return

            if path == "/api/models/reset-health":
                reset_model_health()
                self._send_json(200, {"ok": True, "models_status": get_models_status_snapshot()})
                return

            if path == "/api/test-connection":
                res = GeminiRestClient().test_connection()
                self._send_json(200, {"ok": True, **res, "settings": _public_settings()})
                return

            if path == "/api/create-shortcut":
                msg = _create_desktop_shortcut()
                self._send_json(200, {"ok": True, "message": msg})
                return

            # ---- Pregões: Criar ----
            if path == "/api/pregoes":
                titulo = (body.get("titulo") or "").strip()
                files_payload = body.get("files") or []
                if not files_payload:
                    self._send_json(400, {"error": "Anexe pelo menos 1 arquivo do edital."})
                    return
                if body.get("auto_title_pattern"):
                    set_setting("auto_title_pattern", str(body["auto_title_pattern"]).strip())

                auto_named = 0
                if not titulo:
                    auto_named = 1
                    first_name = Path(files_payload[0].get("name", "Edital")).stem
                    clean_fname = first_name.replace("+", " ").replace("_", " ").strip()[:60]
                    titulo = clean_fname or "Edital"

                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                safe_dir = "".join(c if c.isalnum() or c in "-_" else "_" for c in titulo)[:40] or "edital"
                folder = os.path.join(PREGOES_DIR, f"{stamp}_{safe_dir}_{uuid.uuid4().hex[:8]}")
                try:
                    saved = _save_b64_files(files_payload, folder)
                except Exception:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise
                if not saved:
                    self._send_json(400, {"error": "Nenhum arquivo suportado encontrado (PDF, DOCX, XLSX, TXT ou ZIP)."})
                    return
                pid = create_pregao(titulo, saved, folder, auto_named=auto_named)
                self._send_json(200, {"ok": True, "id": pid, "pregao": _enrich_pregao(get_pregao(pid))})
                return

            # ---- Pregões: Ações ----
            if path.startswith("/api/pregoes/"):
                parts = path.strip("/").split("/")
                pid = int(parts[2])
                action = parts[3] if len(parts) > 3 else ""
                atual = get_pregao(pid)
                if not atual:
                    self._send_json(404, {"error": "Pregão não encontrado."})
                    return
                if "versao_kit" in body and body["versao_kit"] != _versao_kit(atual):
                    raise KitAlterado()

                if action in privacidade.ACOES:
                    privacidade.consumir(path, body.get("autorizacao"))

                if action == "delete":
                    delete_pregao(pid)
                    self._send_json(200, {"ok": True})
                    return

                if action == "rename":
                    if body.get("auto"):
                        new_t = BrainOrchestrator.apply_auto_title(pid, pattern=body.get("pattern"))
                        self._send_json(200, {"ok": True, "titulo": new_t, "pregao": _enrich_pregao(get_pregao(pid))})
                        return
                    new_t = (body.get("titulo") or "").strip()
                    if not new_t:
                        self._send_json(400, {"error": "Informe um nome válido."})
                        return
                    update_pregao(pid, titulo=new_t, auto_named=0)
                    self._send_json(200, {"ok": True, "titulo": new_t, "pregao": _enrich_pregao(get_pregao(pid))})
                    return

                if action == "decision":
                    decision = body.get("boss_decision", "Pendente")
                    notes = body.get("boss_notes", "")
                    status = "Aprovado - Fase 2" if decision == "Aprovado" else ("Descartado" if decision == "Descartado" else "Aguardando decisão")
                    update_pregao(pid, boss_decision=decision, boss_notes=notes, status=status)
                    self._send_json(200, {"ok": True, "pregao": _enrich_pregao(get_pregao(pid))})
                    return

                if action == "outcome":
                    update_pregao(pid, outcome=body.get("outcome", "Em Andamento"), outcome_notes=body.get("outcome_notes", ""))
                    self._send_json(200, {"ok": True, "pregao": _enrich_pregao(get_pregao(pid))})
                    return

                if action == "save-spec":
                    items = body.get("items")
                    if not isinstance(items, list) or not all(isinstance(it, dict) for it in items):
                        raise Aviso("Informe a lista de equipamentos do kit.")
                    for it in items:
                        it.pop("opcoes_modelos", None)
                        for campo in ("quantidade", "preco_unitario"):
                            if it.get(campo) not in (None, "") and numero(it[campo]) < 0:
                                raise Aviso("Quantidade e preço devem ser iguais ou maiores que zero.")
                    update_pregao(pid, especificacao_anterior=atual["spec_json"], spec_json=json.dumps(items, ensure_ascii=False, allow_nan=False))
                    self._send_json(200, {"ok": True, "pregao": _enrich_pregao(get_pregao(pid))})
                    return

                if action == "agent1":
                    jid = _create_job("Analisando o edital e verificando as regras…")
                    def _run1():
                        try:
                            orch = BrainOrchestrator()
                            orch.run_agent1_triagem(pid, status_cb=lambda m: _update_job(jid, message=m))
                            _update_job(
                                jid, status="done", step=1, total=1,
                                message=f"Triagem concluída ({orch.gemini.last_model_used})!",
                                model_used=orch.gemini.last_model_used,
                                routing_log=orch.gemini.last_routing_log,
                                result=_enrich_pregao(get_pregao(pid)),
                            )
                        except Exception as e:
                            _update_job(jid, status="error", error=mensagem(e))
                    threading.Thread(target=_run1, daemon=True).start()
                    self._send_json(200, {"ok": True, "job_id": jid})
                    return

                if action == "agent2":
                    jid = _create_job("Agente 2 cruzando Edital × TR × Anexos para Esclarecimentos e Impugnações...")
                    def _run2():
                        try:
                            orch = BrainOrchestrator()
                            orch.run_agent2_auditoria(pid, status_cb=lambda m: _update_job(jid, message=m))
                            _update_job(
                                jid, status="done", step=1, total=1,
                                message=f"Auditoria concluída ({orch.gemini.last_model_used})!",
                                model_used=orch.gemini.last_model_used,
                                routing_log=orch.gemini.last_routing_log,
                                result=_enrich_pregao(get_pregao(pid)),
                            )
                        except Exception as e:
                            _update_job(jid, status="error", error=mensagem(e))
                    threading.Thread(target=_run2, daemon=True).start()
                    self._send_json(200, {"ok": True, "job_id": jid})
                    return

                if action == "agent3":
                    jid = _create_job("Mapeando itens, referências e lotes do edital…")
                    def _run3():
                        try:
                            orch = BrainOrchestrator()
                            orch.run_agent3_kit(pid, status_cb=lambda m: _update_job(jid, message=m))
                            _update_job(
                                jid, status="done", step=1, total=1,
                                message="Mapeamento do edital concluído.",
                                model_used=orch.gemini.last_model_used,
                                routing_log=orch.gemini.last_routing_log,
                                result=_enrich_pregao(get_pregao(pid)),
                            )
                        except Exception as e:
                            _update_job(jid, status="error", error=mensagem(e))
                    threading.Thread(target=_run3, daemon=True).start()
                    self._send_json(200, {"ok": True, "job_id": jid})
                    return

                if action == "kit-full":
                    jid = _create_job("Montando o kit e pesquisando modelos…")
                    def _run_full():
                        try:
                            orch = BrainOrchestrator()
                            def _cb(step, tot, msg):
                                _update_job(jid, step=step, total=max(tot, 1), message=msg)
                            stats = orch.run_full_kit_pipeline(pid, progress_cb=_cb)
                            enriched = _enrich_pregao(get_pregao(pid))
                            enriched["_agent4_stats"] = {k: v for k, v in stats.items() if k != "items"}
                            _update_job(
                                jid, status="done",
                                message=stats["pausa"]["motivo"] if stats["pausa"] else "Pesquisa concluída.",
                                model_used=orch.gemini.last_model_used,
                                routing_log=orch.gemini.last_routing_log,
                                result=enriched,
                            )
                        except Exception as e:
                            _update_job(jid, status="error", error=mensagem(e))
                    threading.Thread(target=_run_full, daemon=True).start()
                    self._send_json(200, {"ok": True, "job_id": jid})
                    return

                if action == "agent4":
                    jid = _create_job("Pesquisando os modelos e conferindo as especificações…")
                    def _run4():
                        try:
                            orch = BrainOrchestrator()
                            def _cb(step, tot, msg):
                                _update_job(jid, step=step, total=max(tot, 1), message=msg)
                            stats = orch.run_agent4_specify_all(pid, progress_cb=_cb, somente_pendentes=body.get("somente_pendentes") is True)
                            enriched = _enrich_pregao(get_pregao(pid))
                            enriched["_agent4_stats"] = {k: v for k, v in stats.items() if k != "items"}
                            _update_job(
                                jid, status="done",
                                message=stats["pausa"]["motivo"] if stats["pausa"] else "Pesquisa concluída.",
                                model_used=orch.gemini.last_model_used,
                                routing_log=orch.gemini.last_routing_log,
                                result=enriched,
                            )
                        except Exception as e:
                            _update_job(jid, status="error", error=mensagem(e))
                    threading.Thread(target=_run4, daemon=True).start()
                    self._send_json(200, {"ok": True, "job_id": jid})
                    return

                if action == "agent4-item":
                    idx = int(body.get("index", 0))
                    extra = (body.get("extra_instruction") or "").strip()
                    p = get_pregao(pid)
                    items = json.loads(p["spec_json"]) if p and p.get("spec_json") else []
                    kit_obj = json.loads(p["kit_json"]) if p and p.get("kit_json") else {}
                    arch_notes = str(kit_obj.get("observacoes_arquitetura", "") or "")
                    if not (0 <= idx < len(items)):
                        self._send_json(400, {"error": "Item inválido."})
                        return
                    jid = _create_job(f"Re-pesquisando item compatível com o kit: {items[idx].get('equipamento', '')[:42]}...")
                    def _run4i():
                        try:
                            orch = BrainOrchestrator()
                            anchors_now = orch._collect_anchor_context(items, exclude_idx=idx)
                            try:
                                items[idx] = orch.specify_single_item(
                                    items[idx], extra, status_cb=lambda m: _update_job(jid, message=m),
                                    anchor_items=anchors_now, arch_notes=arch_notes,
                                )
                            except GeminiEmEspera as exc:
                                items[idx] = preencher_opcao_local(items[idx], list_catalog())
                                items[idx]["pesquisa_pausada"] = exc.aviso()
                            update_pregao(pid, especificacao_anterior=p["spec_json"], spec_json=json.dumps(items, ensure_ascii=False))
                            _update_job(
                                jid, status="done", step=1, total=1,
                                message=f"Item atualizado ({orch.gemini.last_model_used})!",
                                model_used=orch.gemini.last_model_used,
                                routing_log=orch.gemini.last_routing_log,
                                result=_enrich_pregao(get_pregao(pid)),
                            )
                        except Exception as e:
                            _update_job(jid, status="error", error=mensagem(e))
                    threading.Thread(target=_run4i, daemon=True).start()
                    self._send_json(200, {"ok": True, "job_id": jid})
                    return

                if action == "agent5":
                    margin = float(body.get("margin_pct") or 0.0)
                    if not math.isfinite(margin) or not 0 <= margin <= 200:
                        raise Aviso("Informe uma margem entre 0 e 200%.")
                    info = BrainOrchestrator.run_agent5_build_excel(pid, margin_pct=margin)
                    self._send_json(200, {
                        "ok": True,
                        "filename": info["filename"],
                        "items_count": info["items_count"],
                        "pregao": _enrich_pregao(get_pregao(pid)),
                    })
                    return

                if action == "agent6":
                    if not atual.get("ai_excel_path") or not os.path.isfile(atual["ai_excel_path"]):
                        raise Aviso("Gere a planilha de preços do pregão antes de comparar com a planilha final.")
                    dest = _receber_planilha(body, atual["folder_path"], "Planilha_Final")
                    jid = _create_job("Agente 6 comparando planilha da IA com a planilha final...")
                    def _run6():
                        try:
                            orch = BrainOrchestrator()
                            res = orch.run_agent6_learn_from_boss(pid, dest, status_cb=lambda m: _update_job(jid, message=m))
                            _update_job(
                                jid, status="done", step=1, total=1,
                                message=f"Aprendizado pronto ({orch.gemini.last_model_used})!",
                                model_used=orch.gemini.last_model_used,
                                routing_log=orch.gemini.last_routing_log,
                                result=res,
                            )
                        except Exception as e:
                            _update_job(jid, status="error", error=mensagem(e))
                            Path(dest).unlink(missing_ok=True)
                    threading.Thread(target=_run6, daemon=True).start()
                    self._send_json(200, {"ok": True, "job_id": jid})
                    return

            # ---- Playbook ----
            if path == "/api/rules":
                add_rule(body["titulo"].strip(), body["fase"], body["severidade"], body["descricao"].strip())
                self._send_json(200, {"ok": True, "rules": list_rules()})
                return
            if path.startswith("/api/rules/") and path.endswith("/toggle"):
                rid = int(path.split("/")[3])
                update_rule_status(rid, bool(body.get("ativa", True)))
                self._send_json(200, {"ok": True, "rules": list_rules()})
                return
            if path.startswith("/api/rules/") and path.endswith("/delete"):
                rid = int(path.split("/")[3])
                delete_rule(rid)
                self._send_json(200, {"ok": True, "rules": list_rules()})
                return

            # ---- Lições ----
            if path == "/api/lessons":
                add_lesson(body.get("categoria", "Geral"), body["titulo"].strip(), body["descricao"].strip(), "ativa", body.get("origem_pregao_id"))
                self._send_json(200, {"ok": True, "lessons": list_lessons()})
                return
            if path.startswith("/api/lessons/") and path.endswith("/status"):
                lid = int(path.split("/")[3])
                update_lesson_status(lid, body.get("status", "ativa"))
                self._send_json(200, {"ok": True, "lessons": list_lessons()})
                return
            if path.startswith("/api/lessons/") and path.endswith("/delete"):
                lid = int(path.split("/")[3])
                delete_lesson(lid)
                self._send_json(200, {"ok": True, "lessons": list_lessons()})
                return

            # ---- Catálogo ----
            if path == "/api/catalog":
                add_catalog_item(
                    body.get("categoria", "Geral").strip(),
                    body.get("marca", "").strip(),
                    body.get("modelo", "").strip(),
                    body.get("especificacoes_resumo", "").strip(),
                    body.get("datasheet_url", "").strip(),
                    float(body.get("preco_referencia") or 0),
                    body.get("status", "homologado"),
                    body.get("motivo", "").strip(),
                )
                self._send_json(200, {"ok": True, "catalog": list_catalog()})
                return
            if path.startswith("/api/catalog/") and path.endswith("/delete"):
                cid = int(path.split("/")[3])
                delete_catalog_item(cid)
                self._send_json(200, {"ok": True, "catalog": list_catalog()})
                return

            # ---- Planilha Antiga ----
            if path == "/api/learn-legacy":
                privacidade.consumir(path, body.get("autorizacao"))
                tmp_dest = _receber_planilha(body, PREGOES_DIR, "_legacy")
                jid = _create_job("Agente 6 extraindo padrões e equipamentos da planilha antiga...")
                def _run_leg():
                    try:
                        orch = BrainOrchestrator()
                        res = orch.run_agent6_learn_legacy(tmp_dest, status_cb=lambda m: _update_job(jid, message=m))
                        _update_job(
                            jid, status="done", step=1, total=1,
                            message=f"Extração concluída ({orch.gemini.last_model_used})!",
                            model_used=orch.gemini.last_model_used,
                            routing_log=orch.gemini.last_routing_log,
                            result=res,
                        )
                    except Exception as e:
                        _update_job(jid, status="error", error=mensagem(e))
                    finally:
                        Path(tmp_dest).unlink(missing_ok=True)
                threading.Thread(target=_run_leg, daemon=True).start()
                self._send_json(200, {"ok": True, "job_id": jid})
                return

            self._send_json(404, {"error": "Rota não encontrada."})
        except KitAlterado as exc:
            self._send_json(409, {"error": mensagem(exc)})
        except (ValueError, zipfile.BadZipFile) as exc:
            self._send_json(400, {"error": mensagem(exc)})
        except Exception as exc:
            self._send_json(500, {"error": mensagem(exc)})


def _find_free_port(preferred: int = 8765) -> int:
    for port in (preferred, 8766, 8767, 8768, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    return preferred


def main(abrir_precos=False) -> None:
    port = _find_free_port(8765)
    url = f"http://127.0.0.1:{port}"
    if abrir_precos:
        url += "/#precos"
    print("=" * 64, flush=True)
    print("  CEREBRO DE LICITACOES — CENTRAL DE ANALISE (v8.1)", flush=True)
    print(f"  Rodando em: {url}", flush=True)
    print("  Motor Inteligente de Modelos: Maior Potencia + Queda Automatica", flush=True)
    print("  Mantenha esta janela aberta enquanto usar o sistema.", flush=True)
    print("=" * 64, flush=True)
    with ThreadingHTTPServer(("127.0.0.1", port), AppHandler) as server:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nEncerrando Cerebro de Licitacoes...")


if __name__ == "__main__":
    main()
