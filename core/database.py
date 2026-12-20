import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from typing import Any, Dict, List, Optional

from core import chaves
from core.erros import Aviso


class KitAlterado(Aviso):
    def __init__(self):
        super().__init__("O kit mudou em outra operação. Reabra o pregão para carregar a versão salva.")


_SEM_COMPARACAO = object()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_local_env() -> None:
    env_file = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(env_file):
        return
    with open(env_file, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_local_env()

DATA_DIR = os.path.join(BASE_DIR, "data")
PREGOES_DIR = os.path.join(DATA_DIR, "pregoes")
DB_PATH = os.path.join(DATA_DIR, "cerebro.db")

DEFAULT_MODEL_CATALOG = [
    {"id": "gemini-3.5-pro", "enabled": True},
    {"id": "gemini-3.5-pro-preview", "enabled": True},
    {"id": "gemini-3.5-flash", "enabled": True},
    {"id": "gemini-3.5-flash-preview", "enabled": True},
    {"id": "gemini-3.5-flash-lite", "enabled": True},
    {"id": "gemini-3.5-flash-lite-preview", "enabled": True},
    {"id": "gemini-3.0-pro", "enabled": True},
    {"id": "gemini-3.0-pro-preview", "enabled": True},
    {"id": "gemini-3.0-flash", "enabled": True},
    {"id": "gemini-3.0-flash-preview", "enabled": True},
    {"id": "gemini-3.0-flash-lite", "enabled": True},
    {"id": "gemini-2.5-pro", "enabled": True},
    {"id": "gemini-2.5-flash", "enabled": True},
    {"id": "gemini-2.5-flash-lite", "enabled": True},
    {"id": "gemini-2.0-flash", "enabled": True},
]


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


import threading

_DB_INIT_LOCK = threading.Lock()


def _raw_conn() -> sqlite3.Connection:
    os.makedirs(PREGOES_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA secure_delete=ON")
    return conn


def get_conn() -> sqlite3.Connection:
    conn = _raw_conn()
    try:
        # Auto-cura: se o arquivo .db foi recriado/zerado enquanto o servidor rodava, inicializa tabelas na hora
        row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='settings'").fetchone()
        if not row:
            conn.close()
            init_db()
            conn = _raw_conn()
    except Exception:
        pass
    return conn


def init_db() -> None:
    with _DB_INIT_LOCK:
        _init_db_unlocked()


def _init_db_unlocked() -> None:
    conn = _raw_conn()
    cur = conn.cursor()
    primeiro_playbook = cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rules'").fetchone() is None

    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS pregoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            orgao TEXT DEFAULT '',
            numero_pregao TEXT DEFAULT '',
            pregoeiro TEXT DEFAULT '',
            auto_named INTEGER DEFAULT 0,
            valor_estimado TEXT DEFAULT '',
            data_abertura TEXT DEFAULT '',
            prazo_impugnacao TEXT DEFAULT '',
            status TEXT DEFAULT 'Novo',
            boss_decision TEXT DEFAULT 'Pendente',
            boss_notes TEXT DEFAULT '',
            outcome TEXT DEFAULT 'Em Andamento',
            outcome_notes TEXT DEFAULT '',
            folder_path TEXT DEFAULT '',
            files_json TEXT DEFAULT '[]',
            triagem_json TEXT DEFAULT '',
            auditoria_json TEXT DEFAULT '',
            kit_json TEXT DEFAULT '',
            spec_json TEXT DEFAULT '',
            ai_excel_path TEXT DEFAULT '',
            boss_excel_path TEXT DEFAULT '',
            created_at TEXT,
            updated_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            fase TEXT NOT NULL,
            severidade TEXT NOT NULL,
            descricao TEXT NOT NULL,
            ativa INTEGER DEFAULT 1,
            created_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            origem_pregao_id INTEGER,
            categoria TEXT NOT NULL,
            titulo TEXT NOT NULL,
            descricao TEXT NOT NULL,
            status TEXT DEFAULT 'ativa',
            created_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            categoria TEXT NOT NULL,
            marca TEXT NOT NULL,
            modelo TEXT NOT NULL,
            especificacoes_resumo TEXT DEFAULT '',
            datasheet_url TEXT DEFAULT '',
            preco_referencia REAL DEFAULT 0,
            status TEXT DEFAULT 'homologado',
            motivo TEXT DEFAULT '',
            created_at TEXT
        )
    """)

    # Migração automática segura para bancos já existentes (preserva pasta data)
    existing_cols = {row["name"] for row in cur.execute("PRAGMA table_info(pregoes)").fetchall()}
    if "pregoeiro" not in existing_cols:
        cur.execute("ALTER TABLE pregoes ADD COLUMN pregoeiro TEXT DEFAULT ''")
    if "auto_named" not in existing_cols:
        cur.execute("ALTER TABLE pregoes ADD COLUMN auto_named INTEGER DEFAULT 0")

    env_key = os.getenv("GEMINI_API_KEY", "").strip()
    default_mode = "vertex_express" if env_key.startswith("AQ.") else "auto"

    defaults = {
        "api_mode": default_mode,
        "auto_model_routing": "1",
        "model_cooldown_sec": "90",
        "model_priority_json": json.dumps(DEFAULT_MODEL_CATALOG, ensure_ascii=False),
        "last_model_used": "",
        "last_routing_log": "",
        "default_margin_pct": "0.0",
        "auto_title_pattern": "pregao_orgao_pregoeiro",
    }
    for k, v in defaults.items():
        cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))

    chaves.inicializar(conn)

    # Atualiza apenas o rótulo usado por versões anteriores do painel.
    cur.execute("UPDATE pregoes SET status = 'Aguardando decisão' WHERE status = 'Aguardando Chefe'")

    if primeiro_playbook:
        seed_rules = [
            (
                "Exemplo · Prazo da demonstração",
                "Triagem",
                "Alerta",
                "Neste cenário fictício, destaque entregas previstas em menos de dez dias.",
            ),
            (
                "Exemplo · Conferência das quantidades",
                "Auditoria",
                "Alerta",
                "No edital de demonstração, compare as quantidades do quadro de itens com o anexo.",
            ),
            (
                "Exemplo · Unidade de fornecimento",
                "Engenharia",
                "Diretriz",
                "Registre no kit de demonstração se cada quantidade se refere a peças, caixas ou conjuntos.",
            ),
        ]
        for titulo, fase, sev, desc in seed_rules:
            cur.execute(
                "INSERT INTO rules (titulo, fase, severidade, descricao, ativa, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                (titulo, fase, sev, desc, _now()),
            )

    conn.commit()
    conn.close()


def credencial_gemini():
    with closing(get_conn()) as conn:
        return chaves.ler(conn, DB_PATH)


def get_setting(key: str, default: str = "") -> str:
    if key == "gemini_api_key":
        return credencial_gemini()[0] or default
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row and row["value"] is not None else default


def get_all_settings() -> Dict[str, str]:
    conn = get_conn()
    rows = conn.execute("SELECT key, value FROM settings WHERE key != 'gemini_api_key'").fetchall()
    conn.close()
    return {r["key"]: r["value"] for r in rows}


def set_setting(key: str, value: str) -> None:
    if key == "gemini_api_key":
        with closing(get_conn()) as conn:
            chaves.salvar(conn, DB_PATH, value)
        return
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    conn.commit()
    conn.close()


def get_model_priority_list() -> List[Dict[str, Any]]:
    raw = get_setting("model_priority_json", "")
    if raw:
        try:
            data = json.loads(raw)
            if data == []:
                return []
            if isinstance(data, list) and data:
                cleaned = []
                seen = set()
                for item in data:
                    if isinstance(item, str):
                        mid = item.strip()
                        en = True
                    elif isinstance(item, dict):
                        mid = str(item.get("id", "")).strip()
                        en = bool(item.get("enabled", True))
                    else:
                        continue
                    if mid.startswith("models/"):
                        mid = mid[7:]
                    if mid and mid not in seen:
                        seen.add(mid)
                        cleaned.append({"id": mid, "enabled": en})
                if cleaned:
                    return cleaned
        except Exception:
            pass
    return [dict(x) for x in DEFAULT_MODEL_CATALOG]


def save_model_priority_list(models: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cleaned = []
    seen = set()
    for item in models:
        mid = str(item.get("id", "") if isinstance(item, dict) else item).strip()
        if mid.startswith("models/"):
            mid = mid[7:]
        en = bool(item.get("enabled", True)) if isinstance(item, dict) else True
        if mid and mid not in seen:
            seen.add(mid)
            cleaned.append({"id": mid, "enabled": en})
    set_setting("model_priority_json", json.dumps(cleaned, ensure_ascii=False))
    return cleaned


def create_pregao(titulo: str, saved_files: List[Dict[str, str]], folder_path: str, auto_named: int = 0) -> int:
    conn = get_conn()
    now = _now()
    cur = conn.execute(
        """
        INSERT INTO pregoes (titulo, auto_named, status, folder_path, files_json, created_at, updated_at)
        VALUES (?, ?, 'Novo', ?, ?, ?, ?)
        """,
        (titulo, 1 if auto_named else 0, folder_path, json.dumps(saved_files, ensure_ascii=False), now, now),
    )
    pid = cur.lastrowid
    conn.commit()
    conn.close()
    return pid


def list_pregoes() -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM pregoes ORDER BY updated_at DESC, id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_pregao(pregao_id: int) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM pregoes WHERE id = ?", (pregao_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_pregao(pregao_id: int, *, especificacao_anterior=_SEM_COMPARACAO, **kwargs: Any) -> None:
    if not kwargs:
        return
    kwargs["updated_at"] = _now()
    cols = ", ".join(f"{k} = ?" for k in kwargs.keys())
    vals = list(kwargs.values()) + [pregao_id]
    conn = get_conn()
    sql = f"UPDATE pregoes SET {cols} WHERE id = ?"
    if especificacao_anterior is not _SEM_COMPARACAO:
        sql += " AND spec_json IS ?"
        vals.append(especificacao_anterior)
    try:
        with conn:
            if conn.execute(sql, vals).rowcount != 1:
                raise KitAlterado()
    finally:
        conn.close()


def delete_pregao(pregao_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM pregoes WHERE id = ?", (pregao_id,))
    conn.commit()
    conn.close()


def list_rules(fase: Optional[str] = None, only_active: bool = False) -> List[Dict[str, Any]]:
    conn = get_conn()
    q = "SELECT * FROM rules WHERE 1=1"
    params: List[Any] = []
    if fase:
        q += " AND fase = ?"
        params.append(fase)
    if only_active:
        q += " AND ativa = 1"
    q += " ORDER BY id DESC"
    rows = conn.execute(q, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_rule(titulo: str, fase: str, severidade: str, descricao: str) -> int:
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO rules (titulo, fase, severidade, descricao, ativa, created_at) VALUES (?, ?, ?, ?, 1, ?)",
        (titulo, fase, severidade, descricao, _now()),
    )
    rid = cur.lastrowid
    conn.commit()
    conn.close()
    return rid


def update_rule_status(rule_id: int, ativa: bool) -> None:
    conn = get_conn()
    conn.execute("UPDATE rules SET ativa = ? WHERE id = ?", (1 if ativa else 0, rule_id))
    conn.commit()
    conn.close()


def delete_rule(rule_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
    conn.commit()
    conn.close()


def list_lessons(status: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = get_conn()
    if status:
        rows = conn.execute("SELECT * FROM lessons WHERE status = ? ORDER BY id DESC", (status,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM lessons ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_lesson(
    categoria: str,
    titulo: str,
    descricao: str,
    status: str = "ativa",
    origem_pregao_id: Optional[int] = None,
) -> int:
    conn = get_conn()
    cur = conn.execute(
        """
        INSERT INTO lessons (origem_pregao_id, categoria, titulo, descricao, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (origem_pregao_id, categoria, titulo, descricao, status, _now()),
    )
    lid = cur.lastrowid
    conn.commit()
    conn.close()
    return lid


def update_lesson_status(lesson_id: int, status: str) -> None:
    conn = get_conn()
    conn.execute("UPDATE lessons SET status = ? WHERE id = ?", (status, lesson_id))
    conn.commit()
    conn.close()


def delete_lesson(lesson_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM lessons WHERE id = ?", (lesson_id,))
    conn.commit()
    conn.close()


def list_catalog(status: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = get_conn()
    if status:
        rows = conn.execute("SELECT * FROM catalog WHERE status = ? ORDER BY categoria, marca, modelo", (status,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM catalog ORDER BY status DESC, categoria, marca, modelo").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_catalog_item(
    categoria: str,
    marca: str,
    modelo: str,
    especificacoes_resumo: str = "",
    datasheet_url: str = "",
    preco_referencia: float = 0.0,
    status: str = "homologado",
    motivo: str = "",
) -> int:
    conn = get_conn()
    cur = conn.execute(
        """
        INSERT INTO catalog (categoria, marca, modelo, especificacoes_resumo, datasheet_url, preco_referencia, status, motivo, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (categoria, marca, modelo, especificacoes_resumo, datasheet_url, float(preco_referencia or 0), status, motivo, _now()),
    )
    cid = cur.lastrowid
    conn.commit()
    conn.close()
    return cid


def delete_catalog_item(item_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM catalog WHERE id = ?", (item_id,))
    conn.commit()
    conn.close()
