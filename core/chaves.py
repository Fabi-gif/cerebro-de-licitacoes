"""Credencial local do Gemini. O segredo não faz parte das preferências do painel."""
import ctypes
import os
import threading

from core.erros import Aviso

WINDOWS = os.name == "nt"
_LOCK = threading.RLock()
_SESSAO = {}


class _Blob(ctypes.Structure):
    _fields_ = [("tamanho", ctypes.c_uint32), ("dados", ctypes.c_void_p)]


def _dpapi(dados: bytes, *, proteger: bool) -> bytes:
    """DPAPI do usuário atual. Nunca habilita CRYPTPROTECT_LOCAL_MACHINE."""
    dll = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = dll.CryptProtectData if proteger else dll.CryptUnprotectData
    ptr = ctypes.POINTER(_Blob)
    fn.argtypes = [ptr, ctypes.c_void_p, ptr, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ptr]
    fn.restype = ctypes.c_int
    liberar = ctypes.WinDLL("kernel32").LocalFree
    liberar.argtypes = [ctypes.c_void_p]
    liberar.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(dados)
    entrada = _Blob(len(dados), ctypes.addressof(buf))
    saida = _Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN evita janelas em tarefas de segundo plano.
        if not fn(ctypes.byref(entrada), None, None, None, None, 1, ctypes.byref(saida)):
            raise OSError("Proteção do Windows indisponível.")
        return ctypes.string_at(saida.dados, saida.tamanho)
    finally:
        ctypes.memset(entrada.dados, 0, entrada.tamanho)
        if saida.dados:
            ctypes.memset(saida.dados, 0, saida.tamanho)
            liberar(saida.dados)


def _proteger(chave):
    dados = chave.encode("utf-8")
    try:
        cofre = _dpapi(dados, proteger=True)
        if cofre and _dpapi(cofre, proteger=False) == dados:
            return cofre
    except (OSError, AttributeError):
        pass
    raise Aviso("O Windows não conseguiu proteger a chave. Confira a conta do Windows e tente de novo.")


def _antiga(conn):
    row = conn.execute("SELECT value FROM settings WHERE key='gemini_api_key'").fetchone()
    return (row[0] or "").strip() if row else ""


def inicializar(conn):
    """Executado na transação de inicialização, antes de abrir o servidor."""
    conn.execute("CREATE TABLE IF NOT EXISTS credencial (id INTEGER PRIMARY KEY CHECK (id=1), dpapi BLOB NOT NULL)")
    antiga = _antiga(conn)
    if antiga:
        if not WINDOWS:
            return  # Avisa na tela. Não descarta uma credencial sem cópia protegida.
        try:
            dados = _proteger(antiga)
        except Aviso:
            return  # Preserva o original e o uso local, sem enviar a chave antiga.
        conn.execute("INSERT OR REPLACE INTO credencial VALUES (1, ?)", (dados,))
    conn.execute("DELETE FROM settings WHERE key='gemini_api_key'")


def salvar(conn, banco, chave):
    """Grava somente após verificar a leitura. Vazio remove a chave do painel."""
    if not isinstance(chave, str) or any(c.isspace() for c in chave.strip()):
        raise Aviso("Confira a chave do Gemini. Ela deve estar em uma única linha, sem espaços.")
    chave = chave.strip()
    with _LOCK:
        dados = _proteger(chave) if chave and WINDOWS else None
        with conn:
            conn.execute("DELETE FROM settings WHERE key='gemini_api_key'")
            if dados is not None:
                conn.execute("INSERT OR REPLACE INTO credencial VALUES (1, ?)", (dados,))
            elif not chave:
                conn.execute("DELETE FROM credencial")
        if chave and not WINDOWS:
            _SESSAO[banco] = chave
        else:
            _SESSAO.pop(banco, None)


def ler(conn, banco):
    """Retorna (chave, origem). Somente a origem e a disponibilidade vão à tela."""
    with _LOCK:
        if banco in _SESSAO:
            return _SESSAO[banco], "sessao"
        if _antiga(conn):
            return "", "pendente"
        row = conn.execute("SELECT dpapi FROM credencial WHERE id=1").fetchone()
        if row:
            if WINDOWS:
                try:
                    return _dpapi(row[0], proteger=False).decode("utf-8"), "windows"
                except (OSError, AttributeError, ValueError, TypeError):
                    pass
            return "", "bloqueada"
        chave = os.getenv("GEMINI_API_KEY", "").strip()
        return chave, "ambiente" if chave else "vazia"
