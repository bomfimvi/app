"""Cliente somente-leitura da API do Desk Manager.

Validado contra a API real em 27/11/2026: login em /Login/autenticar
(Authorization = chave do AMBIENTE, corpo {"PublicKey": chave do OPERADOR}) e
lista em /ChamadosSuporte/lista (Authorization = token). Colunas inexistentes
são ignoradas pela API; algumas combinações retornam lista vazia (ex.: Status,
Categoria) - teste uma coluna por vez.

O corpo da busca (Pesquisa, Tatual, Ativo, StatusSLA, Colunas) vem da
documentação do plugin da AutomationEdge para o Desk Manager.
"""
from __future__ import annotations

import os
from pathlib import Path

import requests

DEFAULT_BASE_URL = "https://api.desk.ms"
DEFAULT_LOGIN_PATH = "/Login/autenticar"
DEFAULT_LIST_PATH = "/ChamadosSuporte/lista"

# Colunas documentadas no exemplo do plugin. Outras podem existir: use --probe.
DEFAULT_COLUMNS = [
    "Chave",
    "CodChamado",
    "NomePrioridade",
    "DataCriacao",
    "HoraCriacao",
    "DataFinalizacao",
    "HoraFinalizacao",
    "Assunto",
    "NomeStatus",
    "NomeGrupo",
    "NomeSolicitacao",
    "NomeUsuario",
    "NomeDepartamento",
    "NomeLocal",
]


def load_env(path: Path | None = None) -> None:
    """Carrega KEY=VALUE de um .env simples (sem sobrescrever o ambiente)."""
    env_path = path or Path(__file__).with_name(".env")
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class DeskManagerError(RuntimeError):
    pass


class DeskManagerClient:
    def __init__(self, timeout: int = 30) -> None:
        load_env()
        self.base_url = os.environ.get("DESK_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
        self.operator_key = os.environ.get("DESK_OPERATOR_KEY", "")
        self.env_key = os.environ.get("DESK_ENV_KEY", "")
        self.login_path = os.environ.get("DESK_LOGIN_PATH", DEFAULT_LOGIN_PATH)
        self.list_path = os.environ.get("DESK_LIST_PATH", DEFAULT_LIST_PATH)
        self.timeout = timeout
        self._token: str | None = None
        if not self.operator_key or not self.env_key:
            raise DeskManagerError(
                "Defina DESK_OPERATOR_KEY e DESK_ENV_KEY no .env "
                "(veja .env.example)."
            )

    # -- autenticação -----------------------------------------------------
    def authenticate(self) -> str:
        resp = requests.post(
            f"{self.base_url}{self.login_path}",
            headers={"Authorization": self.env_key},
            json={"PublicKey": self.operator_key},
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            raise DeskManagerError(
                f"Falha no login ({resp.status_code}): {resp.text[:200]}"
            )
        data = resp.json()
        token = data if isinstance(data, str) else data.get("access_token") or data.get("token")
        if not token:
            raise DeskManagerError(f"Resposta de login sem token: {str(data)[:200]}")
        self._token = token
        return token

    # -- consulta de chamados --------------------------------------------
    def _list_page(self, offset: int, status: str, sla: str, search: str,
                   columns: list[str]) -> dict:
        if not self._token:
            self.authenticate()
        body = {
            "Pesquisa": search,
            "Tatual": str(offset) if offset else "",
            "Ativo": status,        # EmAberto | Finalizado | Cancelado | "" (todos)
            "StatusSLA": sla,       # S | A | N
            "Colunas": {c: "on" for c in columns},
        }
        resp = requests.post(
            f"{self.base_url}{self.list_path}",
            headers={"Authorization": self._token},
            json=body,
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            raise DeskManagerError(
                f"Falha na consulta ({resp.status_code}): {resp.text[:200]}"
            )
        return resp.json()

    def list_tickets(self, status: str = "", sla: str = "N", search: str = "",
                     columns: list[str] | None = None,
                     max_records: int = 5000) -> list[dict]:
        """Lista chamados paginando por `Tatual` até max_records (somente leitura)."""
        cols = columns or DEFAULT_COLUMNS
        tickets: list[dict] = []
        offset = 0
        while len(tickets) < max_records:
            page = self._list_page(offset, status, sla, search, cols)
            rows = page.get("root", []) if isinstance(page, dict) else page
            if not rows:
                break
            tickets.extend(rows)
            total = page.get("total") if isinstance(page, dict) else None
            offset += len(rows)
            if total is not None and offset >= int(total):
                break
        return tickets[:max_records]
