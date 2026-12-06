"""Gera relatório (CSV + HTML) de chamados do Desk Manager. Somente leitura.

Exemplos:
  python relatorio.py --probe                 # 1 chamado cru, p/ ver campos e validar a API
  python relatorio.py --status EmAberto
  python relatorio.py --max 2000              # todos os status
  python relatorio.py --columns CodOperador   # código do operador (nome: ver operador.py)
  python relatorio.py --mock                  # teste offline com dados fictícios
"""
from __future__ import annotations

import argparse
import csv
import html
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from desk_client import DEFAULT_COLUMNS, DeskManagerClient, DeskManagerError

# Campos usados para agrupar, se existirem nos dados retornados.
DIMENSIONS = [
    ("NomeStatus", "Por status"),
    ("NomePrioridade", "Por prioridade"),
    ("NomeGrupo", "Por grupo"),
    ("NomeSolicitacao", "Por forma de solicitação"),
    ("NomeDepartamento", "Por departamento"),
    ("NomeLocal", "Por local"),
    ("NomeUsuario", "Por usuário"),
]

MOCK = [
    {"Chave": "1", "CodChamado": "0001", "NomePrioridade": "Alta",
     "DataCriacao": "2026-10-03", "HoraFinalizacao": ""},
    {"Chave": "2", "CodChamado": "0002", "NomePrioridade": "Baixa",
     "DataCriacao": "2026-10-15", "HoraFinalizacao": "14:20"},
    {"Chave": "3", "CodChamado": "0003", "NomePrioridade": "Alta",
     "DataCriacao": "03/11/2026", "HoraFinalizacao": "09:05"},
]


def month_of(value: str) -> str | None:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(str(value).strip()[:19], fmt).strftime("%Y-%m")
        except ValueError:
            continue
    return None


def summarize(tickets: list[dict]) -> list[tuple[str, Counter]]:
    sections: list[tuple[str, Counter]] = []
    for field, title in DIMENSIONS:
        if any(field in t for t in tickets):
            sections.append((title, Counter(str(t.get(field) or "(vazio)") for t in tickets)))
    if any("DataCriacao" in t for t in tickets):
        months = Counter(month_of(t.get("DataCriacao", "")) or "(data inválida)" for t in tickets)
        sections.append(("Por mês de criação", months))
    return sections


def write_csv(tickets: list[dict], path: Path) -> None:
    fields = sorted({k for t in tickets for k in t}, key=lambda k: (k not in DEFAULT_COLUMNS, k))
    with path.open("w", newline="", encoding="utf-8-sig") as fh:  # BOM: abre bem no Excel
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter=";")
        writer.writeheader()
        writer.writerows(tickets)


def write_html(tickets: list[dict], sections, path: Path, title: str) -> None:
    parts = [
        "<!doctype html><meta charset='utf-8'>",
        f"<title>{html.escape(title)}</title>",
        "<style>body{font:15px system-ui;max-width:900px;margin:2rem auto;padding:0 1rem;color:#222}"
        "table{border-collapse:collapse;margin:.5rem 0 1.5rem}td,th{border:1px solid #ccc;padding:4px 10px}"
        "td.n{text-align:right}th{background:#f3f3f3}</style>",
        f"<h1>{html.escape(title)}</h1>",
        f"<p>Gerado em {datetime.now():%d/%m/%Y %H:%M} &middot; <b>{len(tickets)}</b> chamados</p>",
    ]
    for sec_title, counter in sections:
        parts.append(f"<h2>{html.escape(sec_title)}</h2><table><tr><th>Valor</th><th>Qtde</th><th>%</th></tr>")
        for value, n in sorted(counter.items(), key=lambda kv: -kv[1]):
            pct = 100 * n / len(tickets) if tickets else 0
            parts.append(f"<tr><td>{html.escape(value)}</td><td class='n'>{n}</td><td class='n'>{pct:.1f}%</td></tr>")
        parts.append("</table>")
    if not sections:
        parts.append("<p>Nenhum campo de agrupamento nos dados. Use --columns para pedir mais campos.</p>")
    path.write_text("".join(parts), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--status", default="", choices=["", "EmAberto"],
                    help="Filtro 'Ativo' da API. Só 'EmAberto' funciona; Finalizado/Cancelado retornam 0 "
                         "(testado em 27/11/2026). Vazio = todos; filtre Resolvido/Cancelado pelo NomeStatus.")
    ap.add_argument("--sla", default="N", choices=["S", "A", "N"], help="S=com SLA, A=sem SLA, N=todos")
    ap.add_argument("--search", default="", help="Termo de pesquisa livre")
    ap.add_argument("--columns", default="", help="Colunas extras, separadas por vírgula")
    ap.add_argument("--max", type=int, default=5000, help="Máximo de chamados (padrão 5000)")
    ap.add_argument("--out", default="reports", help="Pasta de saída")
    ap.add_argument("--probe", action="store_true", help="Busca 1 página e imprime o JSON cru")
    ap.add_argument("--mock", action="store_true", help="Usa dados fictícios, sem chamar a API")
    args = ap.parse_args()

    columns = DEFAULT_COLUMNS + [c.strip() for c in args.columns.split(",") if c.strip()]

    if args.mock:
        tickets = MOCK
    else:
        try:
            client = DeskManagerClient()
            if args.probe:
                rows = client.list_tickets(args.status, args.sla, args.search, columns, max_records=1)
                print(json.dumps(rows, ensure_ascii=False, indent=2))
                return 0
            tickets = client.list_tickets(args.status, args.sla, args.search, columns, args.max)
        except DeskManagerError as exc:
            print(f"Erro: {exc}")
            return 1

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    label = args.status or "todos"
    csv_path, html_path = out / f"chamados_{label}_{stamp}.csv", out / f"chamados_{label}_{stamp}.html"
    write_csv(tickets, csv_path)
    write_html(tickets, summarize(tickets), html_path, f"Chamados Desk Manager ({label})")
    print(f"{len(tickets)} chamados\n  {csv_path}\n  {html_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
