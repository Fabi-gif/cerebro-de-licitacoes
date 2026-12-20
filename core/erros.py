"""Mensagens escolhidas pelo aplicativo. Não devolva detalhes de bibliotecas ao navegador."""
import zipfile
from urllib.error import HTTPError, URLError


class Aviso(ValueError):
    """Validação para o usuário, sem caminhos, segredos ou conteúdo de exceções."""


class FalhaGemini(RuntimeError):
    """Mensagem pública do adaptador do Gemini."""


def mensagem(exc):
    if isinstance(exc, (Aviso, FalhaGemini)):
        return str(exc)
    if isinstance(exc, zipfile.BadZipFile):
        return "O arquivo está danificado ou em formato incompatível. Confira o arquivo e tente novamente."
    if isinstance(exc, HTTPError):
        return f"O Google recusou a solicitação (HTTP {exc.code}). Confira a chave e o acesso ao modelo."
    if isinstance(exc, (URLError, TimeoutError, ConnectionError)):
        return "Falha de conexão com o Google. Confira sua internet e tente novamente."
    if isinstance(exc, FileNotFoundError):
        return "Arquivo não encontrado. Confira os anexos do pregão."
    if isinstance(exc, PermissionError):
        return "Não foi possível acessar o arquivo. Feche a planilha e confira as permissões."
    if isinstance(exc, ValueError):
        return "Dados inválidos. Confira os campos e arquivos selecionados."
    return "Não foi possível concluir a operação. Confira os dados e tente novamente."
