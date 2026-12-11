"""
Cliente REST 100% nativo em Python (urllib.request) para a API do Google Gemini
com Roteador Inteligente de Modelos:
  1. Aberto a todos os modelos disponíveis na conta (descoberta automática + cadastro manual).
  2. Sempre prioriza o modelo de MAIOR POTÊNCIA disponível (ex.: Pro > Flash > Flash-Lite, versões mais novas primeiro).
  3. Se um modelo estiver lotado/sem cota (429/503/500/timeout) ou indisponível (404), cai automaticamente
     para o próximo modelo da fila sem interromper o trabalho.
  4. Auto-recuperação: modelos lotados entram em cooldown curto (padrão 90s) e voltam automaticamente ao topo
     da prioridade na próxima chamada assim que o tempo passa — sempre buscando voltar à maior potência.
"""
import base64
from copy import copy
import hashlib
import json
import math
import os
import re
import socket
import threading
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from core.database import (
    DEFAULT_MODEL_CATALOG,
    get_model_priority_list,
    get_setting,
    save_model_priority_list,
    set_setting,
)
from core.xlsx_stdlib import read_docx_to_text, read_xlsx_to_text

MAX_INLINE_PDF_BYTES = 19 * 1024 * 1024

# Mapa global thread-safe de saúde dos modelos na sessão atual
# Chave: model_id -> {"state": "ok"|"cooldown"|"unavailable", "cooldown_until": float, "reason": str, "last_ok": float}
_HEALTH_LOCK = threading.Lock()
_MODEL_HEALTH: Dict[str, Dict[str, Any]] = {}


class GeminiEmEspera(RuntimeError):
    def __init__(self, segundos, motivo, por_modelo=False, repetir=True):
        self.ate = time.time() + segundos
        self.motivo = motivo
        self.por_modelo = por_modelo
        self.repetir = repetir
        super().__init__(segundos, motivo, por_modelo, repetir)

    def __str__(self):
        segundos = max(0, math.ceil(self.ate - time.time()))
        if self.repetir and segundos:
            return f"{self.motivo} Tente novamente em {segundos} s."
        return self.motivo

    def aviso(self):
        return {"motivo": self.motivo, "retomar_apos": self.ate if self.repetir else None}


_LIMITES: Dict[tuple, GeminiEmEspera] = {}


def _limite_da_resposta(exc, espera_padrao):
    try:
        erro = json.loads(exc.read()).get("error") or {}
    except (ValueError, AttributeError, OSError, TypeError):
        erro = {}
    if not isinstance(erro, dict):
        erro = {}
    detalhes = [d for d in (erro.get("details") or []) if isinstance(d, dict)]
    violacoes = [v for d in detalhes for v in (d.get("violations") or []) if isinstance(v, dict)]
    texto = str(erro.get("message", "")).lower()
    ids = " ".join(str(v.get("quotaId", "")) + " " + str(v.get("quotaMetric", "")) for v in violacoes).lower()
    por_modelo = bool(violacoes) and all(isinstance(v.get("quotaDimensions"), dict)
                                        and v["quotaDimensions"].get("model") for v in violacoes)
    zero = any(str(v.get("quotaValue")) == "0" for v in violacoes) or re.search(r"\blimit:\s*0\b", texto)
    diario = any(t in ids + " " + texto for t in ("perday", "per day", "per_day", "daily"))
    intervalos = []
    cabecalho = (exc.headers or {}).get("Retry-After", "")
    try:
        intervalos.append(float(cabecalho))
    except (ValueError, TypeError):
        try:
            intervalos.append(parsedate_to_datetime(cabecalho).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            pass
    for d in detalhes:
        atraso = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(d.get("retryDelay", "")))
        if atraso:
            intervalos.append(float(atraso.group(1)))
    intervalos = [n for n in intervalos if math.isfinite(n) and n >= 0]
    espera = max(1, max(intervalos, default=espera_padrao))
    if zero:
        motivo = "O Gemini informou cota zero para esta operação (429). Confira a cota do projeto para o modelo."
    elif diario:
        motivo = "O Gemini informou que a cota diária foi atingida (429). Retome quando a cota for renovada."
    else:
        motivo = "O Gemini limitou as solicitações (429)."
    return GeminiEmEspera(espera, motivo, por_modelo, not (zero or diario))

EXCLUDED_MODEL_KEYWORDS = (
    "embedding",
    "aqa",
    "imagen",
    "veo",
    "tts",
    "native-audio",
    "audio",
    "robotics",
    "computer-use",
    "live",
    "image-generation",
    "-image",
    "gemma",
    "learnlm",
    "transcribe",
    "tuning",
    "bison",
    "gecko",
    "palm",
)


def is_usable_gemini_model(model_id: str) -> bool:
    m = (model_id or "").strip().lower()
    if m.startswith("models/"):
        m = m[7:]
    if "gemini" not in m:
        return False
    return not any(bad in m for bad in EXCLUDED_MODEL_KEYWORDS)


def rank_model_power(model_id: str) -> Tuple[int, int, int, str]:
    """
    Calcula pontuação de potência para ordenação decrescente:
      1) Versão numérica (ex.: 4.0 > 3.5 > 3.0 > 2.5 > 2.0 > 1.5)
      2) Tier de capacidade (Ultra > Pro > Thinking/Reasoning > Flash > Flash-Lite/Nano)
      3) Estabilidade (estável > latest > dated > preview > exp)
    """
    m = (model_id or "").strip().lower()
    if m.startswith("models/"):
        m = m[7:]

    # Versão (ex.: gemini-3.5-pro -> 350, gemini-3-pro -> 300)
    ver_score = 100
    mv = re.search(r"gemini-(\d+)(?:\.(\d+))?", m)
    if mv:
        major = int(mv.group(1))
        minor = int(mv.group(2)) if mv.group(2) is not None else 0
        ver_score = major * 100 + minor * 10

    # Tier de potência por tokens (evita falso positivo como "mini" dentro de "gemini")
    tokens = set(re.split(r"[^a-z0-9]+", m))
    if "ultra" in tokens:
        tier_score = 500
    elif "pro" in tokens:
        tier_score = 400
    elif tokens & {"lite", "nano", "mini"}:
        tier_score = 200
    elif "flash" in tokens:
        tier_score = 300
    else:
        tier_score = 250

    # Estabilidade (estável primeiro, depois preview, depois exp)
    if "exp" in m:
        stab_score = 5
    elif "preview" in m:
        stab_score = 10
    elif re.search(r"-\d{2}-\d{2}$|-\d{3}$", m):
        stab_score = 15
    elif "latest" in m:
        stab_score = 18
    else:
        stab_score = 25

    return (ver_score, tier_score, stab_score, m)


def reset_model_health() -> None:
    with _HEALTH_LOCK:
        _MODEL_HEALTH.clear()


def _mark_health(model_id: str, state: str, reason: str = "", cooldown_sec: float = 0.0) -> None:
    now = time.time()
    with _HEALTH_LOCK:
        entry = _MODEL_HEALTH.get(model_id, {})
        entry["state"] = state
        entry["reason"] = reason
        if state == "cooldown":
            entry["cooldown_until"] = now + max(cooldown_sec, 10.0)
        elif state == "ok":
            entry["cooldown_until"] = 0.0
            entry["last_ok"] = now
        elif state == "unavailable":
            entry["cooldown_until"] = 0.0
        _MODEL_HEALTH[model_id] = entry


def get_models_status_snapshot(conta=None, vertex=None) -> List[Dict[str, Any]]:
    """Retorna a fila ordenada de modelos com status em tempo real para a interface."""
    now = time.time()
    cfg_list = get_model_priority_list()
    if conta is None:
        key = (get_setting("gemini_api_key") or os.getenv("GEMINI_API_KEY", "")).strip()
        conta = hashlib.sha256(key.encode()).digest()
        modo = get_setting("api_mode", "auto")
        vertex = modo == "vertex_express" or (modo == "auto" and key.startswith("AQ."))
    out: List[Dict[str, Any]] = []
    with _HEALTH_LOCK:
        for idx, item in enumerate(cfg_list, start=1):
            mid = item["id"]
            h = _MODEL_HEALTH.get(mid, {})
            st = h.get("state", "ok")
            rem = 0
            reason = h.get("reason", "")
            if st == "cooldown":
                cd_until = float(h.get("cooldown_until", 0.0))
                if now >= cd_until:
                    # Cooldown expirou -> volta automaticamente a ficar disponível!
                    st = "ok"
                    reason = "Recuperado automaticamente"
                    h["state"] = "ok"
                    h["cooldown_until"] = 0.0
                else:
                    rem = int(round(cd_until - now))
            for alvo in ("", mid):
                pausa = _LIMITES.get((conta, vertex, alvo))
                if pausa and pausa.ate > now:
                    st, rem, reason = "cooldown", math.ceil(pausa.ate - now), pausa.motivo
                    break
            out.append({
                "rank": idx,
                "id": mid,
                "enabled": bool(item.get("enabled", True)),
                "health_state": st,
                "cooldown_remaining": rem,
                "reason": reason,
            })
    return out


class GeminiRestClient:
    def __init__(self, api_key: Optional[str] = None, api_mode: Optional[str] = None):
        self.api_key = (api_key or get_setting("gemini_api_key") or os.getenv("GEMINI_API_KEY", "")).strip()
        if not self.api_key:
            raise ValueError("Chave da API do Gemini não configurada. Vá em Configurações e informe sua chave.")

        mode = (api_mode or get_setting("api_mode", "auto") or "auto").strip().lower()
        if mode == "vertex_express":
            self.use_vertex = True
        elif mode == "ai_studio":
            self.use_vertex = False
        else:
            self.use_vertex = self.api_key.startswith("AQ.")

        self.auto_routing = get_setting("auto_model_routing", "1") != "0"
        try:
            self.cooldown_sec = max(15.0, float(get_setting("model_cooldown_sec", "90") or "90"))
        except Exception:
            self.cooldown_sec = 90.0

        self.last_model_used: str = ""
        self.last_routing_log: str = ""
        self.last_used_web_search: bool = False
        self._conta = hashlib.sha256(self.api_key.encode()).digest()

    def _endpoint(self, model: str, use_vertex: bool) -> Tuple[str, Dict[str, str]]:
        clean_m = model.strip()
        if clean_m.startswith("models/"):
            clean_m = clean_m[7:]
        m = quote(clean_m, safe="-._")
        k = quote(self.api_key, safe="")
        if use_vertex:
            url = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{m}:generateContent?key={k}"
            headers = {"Content-Type": "application/json"}
        else:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
            headers = {"Content-Type": "application/json", "x-goog-api-key": self.api_key}
        return url, headers

    def _post_raw(self, model: str, payload: Dict[str, Any], use_vertex: bool, timeout: int = 240) -> Dict[str, Any]:
        url, headers = self._endpoint(model, use_vertex)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = Request(url, data=body, headers=headers, method="POST")
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _espera_ativa(self, use_vertex, modelo):
        with _HEALTH_LOCK:
            for alvo in ("", modelo):
                chave = (self._conta, use_vertex, alvo)
                pausa = _LIMITES.get(chave)
                if pausa and pausa.ate > time.time():
                    return copy(pausa)
                _LIMITES.pop(chave, None)
        return None

    def _solicitar(self, mid, payload, use_vertex, timeout, status_cb=None):
        for tentativa in range(2):
            pausa = self._espera_ativa(use_vertex, mid)
            if pausa:
                raise pausa
            try:
                return self._post_raw(mid, payload, use_vertex=use_vertex, timeout=timeout)
            except HTTPError as exc:
                if exc.code != 429:
                    raise
                pausa = _limite_da_resposta(exc, self.cooldown_sec)
            except URLError as exc:
                if isinstance(exc.reason, socket.gaierror) or getattr(exc.reason, "winerror", None) == 10013:
                    raise GeminiEmEspera(self.cooldown_sec, "O computador não conseguiu conectar ao Gemini. Confira a conexão de rede.") from exc
                raise
            chave = (self._conta, use_vertex, mid if pausa.por_modelo else "")
            with _HEALTH_LOCK:
                anterior = _LIMITES.get(chave)
                if anterior and anterior.ate > pausa.ate:
                    pausa = copy(anterior)
                _LIMITES[chave] = copy(pausa)
            segundos = max(0, pausa.ate - time.time())
            if tentativa or not pausa.repetir or segundos > 8:
                raise pausa
            if status_cb:
                status_cb(f"O Gemini pediu uma pausa. Nova tentativa em {math.ceil(segundos)} s.")
            time.sleep(segundos)

    def _fetch_live_models(self, use_vertex: bool) -> List[str]:
        """Tenta consultar a lista viva de modelos diretamente da API do Google."""
        k = quote(self.api_key, safe="")
        candidates_urls: List[Tuple[str, Dict[str, str]]] = []
        if use_vertex:
            candidates_urls.append((f"https://aiplatform.googleapis.com/v1/publishers/google/models?pageSize=100&key={k}", {}))
            candidates_urls.append((f"https://aiplatform.googleapis.com/v1beta1/publishers/google/models?pageSize=100&key={k}", {}))
        else:
            candidates_urls.append(("https://generativelanguage.googleapis.com/v1beta/models?pageSize=100", {"x-goog-api-key": self.api_key}))

        found: List[str] = []
        for url, headers in candidates_urls:
            try:
                req = Request(url, headers=headers, method="GET")
                with urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                models_arr = data.get("models") or data.get("publisherModels") or []
                for m_obj in models_arr:
                    raw_name = str(m_obj.get("name") or "")
                    # Ex.: "models/gemini-3.5-flash" ou "publishers/google/models/gemini-3.5-pro"
                    short_name = raw_name.split("/")[-1].strip()
                    methods = m_obj.get("supportedGenerationMethods") or []
                    if methods and "generateContent" not in methods:
                        continue
                    if is_usable_gemini_model(short_name):
                        found.append(short_name)
                if found:
                    break
            except Exception:
                continue
        return sorted(set(found), key=rank_model_power, reverse=True)

    def discover_and_rank_models(self) -> Dict[str, Any]:
        """
        Descobre modelos ao vivo na API (AI Studio ou Vertex Express), mescla com a base
        de modelos modernos e ordena rigorosamente da MAIOR POTÊNCIA para a menor.
        """
        live_models: List[str] = []
        discovered_via = ""

        for try_vertex in (self.use_vertex, not self.use_vertex):
            live = self._fetch_live_models(try_vertex)
            if live:
                live_models = live
                discovered_via = "Vertex AI Express" if try_vertex else "Google AI Studio"
                break

        existing = get_model_priority_list()
        if not live_models:
            return {"live_count": 0, "live_models": [], "discovered_via": "Lista já configurada",
                    "models_status": get_models_status_snapshot()}
        with _HEALTH_LOCK:
            for mid in live_models:
                if _MODEL_HEALTH.get(mid, {}).get("state") == "unavailable":
                    _MODEL_HEALTH.pop(mid)
        disabled_set = {x["id"] for x in existing if not x.get("enabled", True)}

        merged_ids = set(live_models)
        for item in existing:
            if is_usable_gemini_model(item["id"]):
                merged_ids.add(item["id"])
        for item in DEFAULT_MODEL_CATALOG:
            merged_ids.add(item["id"])

        ranked_ids = sorted(live_models, key=rank_model_power, reverse=True) + sorted(merged_ids.difference(live_models), key=rank_model_power, reverse=True)
        new_list = [{"id": mid, "enabled": (mid not in disabled_set)} for mid in ranked_ids]
        save_model_priority_list(new_list)

        return {
            "live_count": len(live_models),
            "live_models": live_models,
            "discovered_via": discovered_via or "Catálogo inteligente integrado",
            "models_status": get_models_status_snapshot(),
        }

    def _get_candidate_queue(self) -> List[str]:
        """
        Respeita a prioridade configurada e as pausas dos modelos e do serviço.
        """
        snap = get_models_status_snapshot(self._conta, self.use_vertex)
        enabled = [m for m in snap if m["enabled"]]
        if not enabled:
            raise ValueError("Ative pelo menos um modelo nas Configurações.")

        if not self.auto_routing:
            enabled = enabled[:1]
        ready = []
        pausas = []
        for m in enabled:
            pausa = self._espera_ativa(self.use_vertex, m["id"])
            if pausa:
                pausas.append(pausa)
            elif m["health_state"] == "ok":
                ready.append(m["id"])
        if ready:
            return ready
        if pausas:
            raise min(pausas, key=lambda x: x.ate)
        em_espera = [m["cooldown_remaining"] for m in enabled if m["health_state"] == "cooldown"]
        if em_espera:
            raise GeminiEmEspera(min(em_espera), "Os modelos estão em espera após uma falha temporária.")
        raise ValueError("Nenhum modelo habilitado está disponível. Em Configurações, use Detectar Modelos da API.")

    @staticmethod
    def _extract_answer_text(resp_json: Dict[str, Any]) -> str:
        cands = resp_json.get("candidates") or []
        if not cands:
            raise ValueError(f"Resposta sem candidatos da API: {str(resp_json)[:300]}")
        parts = (cands[0].get("content") or {}).get("parts") or []
        texts = [p.get("text", "") for p in parts if "text" in p and not p.get("thought")]
        return "\n".join(texts).strip()

    @staticmethod
    def _extract_grounding_urls(resp_json: Dict[str, Any]) -> List[Dict[str, str]]:
        urls: List[Dict[str, str]] = []
        try:
            for cand in resp_json.get("candidates") or []:
                gm = cand.get("groundingMetadata") or cand.get("grounding_metadata") or {}
                for ch in gm.get("groundingChunks") or gm.get("grounding_chunks") or []:
                    web = ch.get("web") or {}
                    if web.get("uri"):
                        urls.append({"titulo": web.get("title", ""), "url": web.get("uri", "")})
        except Exception:
            pass
        return urls

    @staticmethod
    def extract_json(text: str) -> Any:
        if not text:
            raise ValueError("Resposta vazia recebida do Gemini.")
        cleaned = text.strip()
        candidates: List[str] = []
        for m in re.finditer(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", cleaned, re.DOTALL):
            candidates.append(m.group(1).strip())

        s_obj = cleaned.find("{")
        s_arr = cleaned.find("[")
        starts = [x for x in (s_obj, s_arr) if x != -1]
        if starts:
            st = min(starts)
            en = cleaned.rfind("}") if cleaned[st] == "{" else cleaned.rfind("]")
            if en > st:
                candidates.append(cleaned[st : en + 1])
        candidates.append(cleaned)

        last_err: Optional[Exception] = None
        for cand in candidates:
            try:
                return json.loads(cand)
            except Exception as e:
                last_err = e
                # Tenta remover vírgulas sobrando antes de } ou ]
                fixed = re.sub(r",\s*([}\]])", r"\1", cand)
                try:
                    return json.loads(fixed)
                except Exception:
                    continue
        raise ValueError(f"JSON inválido na resposta: {last_err}")

    def _build_file_parts(self, file_paths: List[str]) -> List[Dict[str, Any]]:
        parts: List[Dict[str, Any]] = []
        for path in file_paths:
            if not os.path.exists(path):
                continue
            ext = Path(path).suffix.lower()
            size = os.path.getsize(path)
            if ext == ".pdf":
                if size > MAX_INLINE_PDF_BYTES:
                    raise ValueError(
                        f"O PDF '{os.path.basename(path)}' tem {size / (1024*1024):.1f} MB (acima de 19 MB). "
                        "Comprima ou divida o PDF."
                    )
                with open(path, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("ascii")
                parts.append({"inlineData": {"mimeType": "application/pdf", "data": b64}})
            elif ext == ".docx":
                txt = read_docx_to_text(path)
                if not txt.strip():
                    raise ValueError(f"Nenhum texto legível no anexo {os.path.basename(path)}.")
                if txt:
                    parts.append({"text": txt})
            elif ext == ".xls":
                raise ValueError("Converta o arquivo .xls para .xlsx no Excel e cadastre o edital com a nova planilha.")
            elif ext == ".xlsx":
                txt = read_xlsx_to_text(path)
                if not txt.strip():
                    raise ValueError(f"Nenhum texto legível no anexo {os.path.basename(path)}.")
                if txt:
                    parts.append({"text": f"=== PLANILHA ANEXA: {os.path.basename(path)} ===\n{txt}"})
            elif ext in (".txt", ".csv", ".md"):
                raw = Path(path).read_bytes()
                encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
                try:
                    txt = raw.decode(encoding)
                except UnicodeDecodeError:
                    txt = raw.decode("cp1252")
                if not txt.strip():
                    raise ValueError(f"Nenhum texto legível no anexo {os.path.basename(path)}.")
                parts.append({"text": f"=== TEXTO ANEXO: {os.path.basename(path)} ===\n{txt}"})
        return parts

    def test_connection(self) -> Dict[str, Any]:
        """
        Descobre modelos, testa em ordem de MAIOR POTÊNCIA até encontrar o melhor modelo
        ativo na conta e alterna automaticamente entre Vertex Express e AI Studio se necessário.
        """
        disc = self.discover_and_rank_models()
        queue = self._get_candidate_queue()
        payload = {"contents": [{"role": "user", "parts": [{"text": "Responda apenas com: CONEXAO_OK"}]}]}

        last_err = ""
        tried_log: List[str] = []

        for try_vertex in (self.use_vertex, not self.use_vertex):
            auth_failed = False
            pausas = []
            for mid in queue:
                try:
                    resp = self._solicitar(mid, payload, use_vertex=try_vertex, timeout=25)
                    txt = self._extract_answer_text(resp)
                    if not txt:
                        raise ValueError("O modelo devolveu uma resposta sem texto.")
                    self.use_vertex = try_vertex
                    label = "Vertex AI Express" if try_vertex else "Google AI Studio"
                    set_setting("api_mode", "vertex_express" if try_vertex else "ai_studio")
                    _mark_health(mid, "ok", "Validado")
                    tried_log.append(f"{mid} (OK)")
                    route_str = " → ".join(tried_log)
                    set_setting("last_model_used", mid)
                    set_setting("last_routing_log", route_str)
                    return {
                        "reply": txt,
                        "mode": label,
                        "best_model": mid,
                        "routing_log": route_str,
                        "live_count": disc["live_count"],
                        "models_status": get_models_status_snapshot(),
                    }
                except GeminiEmEspera as pausa:
                    if not pausa.por_modelo:
                        raise
                    pausas.append(pausa)
                    continue
                except HTTPError as exc:
                    detail = ""
                    try:
                        detail = exc.read().decode("utf-8", errors="ignore")[:260]
                    except Exception:
                        pass
                    last_err = f"{mid} HTTP {exc.code}: {detail}"
                    if exc.code in (401, 403):
                        auth_failed = True
                        break
                    elif exc.code == 404:
                        _mark_health(mid, "unavailable", "Indisponível / descontinuado nesta conta (404)")
                        tried_log.append(f"{mid} (404)")
                        continue
                    elif exc.code in (500, 503, 504):
                        _mark_health(mid, "cooldown", f"Lotado/temporário (HTTP {exc.code})", self.cooldown_sec)
                        tried_log.append(f"{mid} ({exc.code})")
                        continue
                    else:
                        tried_log.append(f"{mid} ({exc.code})")
                        continue
                except Exception as exc:
                    last_err = f"{mid}: {exc}"
                    tried_log.append(f"{mid} (erro)")
                    continue
            if pausas and not auth_failed:
                raise min(pausas, key=lambda x: x.ate)
            if not auth_failed and last_err and "HTTP 401" not in last_err and "HTTP 403" not in last_err:
                # Se não foi erro de autenticação e já varreu tudo nesse endpoint, tenta o outro só por garantia
                continue

        raise RuntimeError(f"Nenhum modelo respondeu na conexão. Último erro: {last_err}")

    def generate_json(
        self,
        prompt: str,
        file_paths: Optional[List[str]] = None,
        temperature: float = 0.15,
        use_search: bool = False,
        status_cb: Optional[Callable[[str], None]] = None,
    ) -> Any:
        """
        Executa a chamada tentando SEMPRE o modelo de maior potência disponível.
        Se estiver lotado (429/503/500/timeout) ou indisponível (404), cai automaticamente
        para o próximo modelo. Se a busca web (googleSearch) não for suportada pelo modelo/chave,
        faz fallback imediato no mesmo modelo sem interromper a especificação.
        """
        parts: List[Dict[str, Any]] = []
        if file_paths:
            parts.extend(self._build_file_parts(file_paths))
        parts.append({"text": prompt})

        def _build_payload(with_search: bool, reinforce_json: bool = False) -> Dict[str, Any]:
            p_copy = list(parts)
            if reinforce_json:
                p_copy[-1] = {
                    "text": prompt + "\n\nATENÇÃO: Retorne EXCLUSIVAMENTE um JSON válido, sem nenhum texto fora do JSON."
                }
            gen_cfg: Dict[str, Any] = {"temperature": temperature}
            if not with_search:
                gen_cfg["responseMimeType"] = "application/json"
            pl: Dict[str, Any] = {
                "contents": [{"role": "user", "parts": p_copy}],
                "generationConfig": gen_cfg,
            }
            if with_search:
                pl["tools"] = [{"googleSearch": {}}]
            return pl

        queue = self._get_candidate_queue()
        route_steps: List[str] = []
        last_error: Optional[Exception] = None
        pausas = []

        for mid in queue:
            # Se use_search=True, tenta primeiro com Google Search e, se a API rejeitar a tool (HTTP 400/501) ou retornar JSON quebrado,
            # tenta imediatamente no MESMO modelo sem a tool para nunca deixar o item sem marca/modelo!
            search_modes = [True, False] if use_search else [False]

            for with_search in search_modes:
                if status_cb:
                    tag = " (+Busca Web)" if with_search else (" (modo direto)" if use_search else "")
                    status_cb(f"Executando com {mid}{tag}...")

                move_next_model = False
                for json_try in range(2):
                    payload = _build_payload(with_search=with_search, reinforce_json=(json_try == 1))
                    try:
                        resp = self._solicitar(mid, payload, self.use_vertex, 240, status_cb)
                        raw_text = self._extract_answer_text(resp)
                        data = self.extract_json(raw_text)

                        _mark_health(mid, "ok", "Respondendo normalmente")
                        suffix = "+Web" if with_search else ""
                        route_steps.append(f"{mid}{suffix} (OK)")
                        self.last_model_used = mid
                        self.last_used_web_search = bool(with_search and self._extract_grounding_urls(resp))
                        self.last_routing_log = " → ".join(route_steps)
                        set_setting("last_model_used", self.last_model_used)
                        set_setting("last_routing_log", self.last_routing_log)

                        if isinstance(data, dict):
                            if with_search:
                                urls = self._extract_grounding_urls(resp)
                                if urls:
                                    data["fontes_web_detectadas"] = urls
                                data["_used_web_search"] = self.last_used_web_search
                            elif use_search:
                                data["_used_web_search"] = False
                        return data

                    except GeminiEmEspera as pausa:
                        if not pausa.por_modelo:
                            raise
                        pausas.append(pausa)
                        route_steps.append(f"{mid} (429)")
                        move_next_model = True
                        break
                    except HTTPError as exc:
                        detail = ""
                        try:
                            detail = exc.read().decode("utf-8", errors="ignore")[:350]
                        except Exception:
                            pass
                        last_error = RuntimeError(f"[{mid}] HTTP {exc.code}: {detail}")

                        if exc.code in (401, 403):
                            alt_vertex = not self.use_vertex
                            try:
                                resp = self._solicitar(mid, payload, alt_vertex, 240, status_cb)
                                self.use_vertex = alt_vertex
                                set_setting("api_mode", "vertex_express" if alt_vertex else "ai_studio")
                                raw_text = self._extract_answer_text(resp)
                                data = self.extract_json(raw_text)
                                urls = self._extract_grounding_urls(resp) if with_search else []
                                self.last_used_web_search = bool(urls)
                                if isinstance(data, dict) and urls:
                                    data["fontes_web_detectadas"] = urls
                                _mark_health(mid, "ok", "Respondendo normalmente")
                                route_steps.append(f"{mid} (OK)")
                                self.last_model_used = mid
                                self.last_routing_log = " → ".join(route_steps)
                                set_setting("last_model_used", self.last_model_used)
                                set_setting("last_routing_log", self.last_routing_log)
                                return data
                            except GeminiEmEspera as pausa:
                                if not pausa.por_modelo:
                                    raise
                                pausas.append(pausa)
                                route_steps.append(f"{mid} (429)")
                                move_next_model = True
                                break
                            except Exception as exc2:
                                last_error = exc2
                                route_steps.append(f"{mid} ({exc.code})")
                                move_next_model = True
                                break

                        if exc.code == 404:
                            _mark_health(mid, "unavailable", "Não disponível nesta conta (404)")
                            route_steps.append(f"{mid} (404)")
                            if status_cb:
                                status_cb(f"{mid} indisponível (404), tentando próximo modelo...")
                            move_next_model = True
                            break

                        if exc.code in (500, 503, 504):
                            _mark_health(mid, "cooldown", f"Lotado/sobrecarregado (HTTP {exc.code})", self.cooldown_sec)
                            route_steps.append(f"{mid} (lotado {exc.code})")
                            if status_cb:
                                status_cb(f"{mid} lotado (HTTP {exc.code}), caindo para próximo modelo...")
                            move_next_model = True
                            break

                        if exc.code in (400, 501) and with_search:
                            route_steps.append(f"{mid} (sem Busca Web -> modo direto)")
                            if status_cb:
                                status_cb(f"{mid} sem Busca Web nessa chave, usando modo direto...")
                            # Sai do loop de json_try para tentar with_search=False no mesmo modelo
                            break

                        route_steps.append(f"{mid} (HTTP {exc.code})")
                        move_next_model = True
                        break

                    except (URLError, TimeoutError, OSError) as exc:
                        last_error = exc
                        _mark_health(mid, "cooldown", "Timeout / erro de rede", self.cooldown_sec)
                        route_steps.append(f"{mid} (timeout)")
                        if status_cb:
                            status_cb(f"{mid} demorou demais, caindo para próximo modelo...")
                        move_next_model = True
                        break

                    except (ValueError, KeyError, json.JSONDecodeError) as exc:
                        last_error = exc
                        if json_try == 0:
                            time.sleep(1)
                            continue
                        route_steps.append(f"{mid} (JSON inválido)")
                        # Se falhou JSON no modo com busca, ainda tenta with_search=False (que usa responseMimeType JSON!)
                        if not with_search:
                            move_next_model = True
                        break

                if move_next_model:
                    break

        if pausas:
            raise min(pausas, key=lambda x: x.ate)
        raise RuntimeError(
            f"Todos os modelos disponíveis falharam ({' → '.join(route_steps)}). Último erro: {last_error}"
        )
