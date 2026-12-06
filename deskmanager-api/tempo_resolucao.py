"""Tempo de resolução de chamados do Desk Manager, por grupo e por sistema.

O Desk Manager não tem campo "sistema": ele é inferido do Assunto, que traz o
caminho do catálogo (ex.: "Estou com Problema! - Sistemas - Winthor").
Regras em SISTEMAS (ordem importa: a primeira que casar vence).

Tempo = DataFinalizacao+HoraFinalizacao - DataCriacao+HoraCriacao, em horas
corridas (inclui noites e fins de semana). Só chamados com status Resolvido.

Uso:  python tempo_resolucao.py [--max 20000] [--out reports]
"""
from __future__ import annotations

import argparse
import csv
import html
import re
import statistics as st
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from desk_client import DEFAULT_COLUMNS, DeskManagerClient, DeskManagerError

# (nome do sistema, regex aplicada ao Assunto normalizado: sem acento, minúsculo)
SISTEMAS: list[tuple[str, str]] = [
    # Rotinas/relatórios numerados (ROTINA 1095, REL 8059, ERRO NA TELA 737) são Winthor
    ("Winthor", r"winthor|\brotinas?\b|\brel(atorio)? ?\d+|erro na tela \d+"),
    ("SICF", r"\bsicf\b"),
    ("WMS", r"\bwms\b"),
    ("Power BI", r"power ?bi"),
    ("Linkup", r"linkup"),
    ("Desk Manager", r"desk manager"),
    ("Clube de Vendas", r"clube (da|de) venda"),
    ("RM", r"(^|[ -])rm( |$)"),
    ("Pathfind", r"pathfind"),
    ("Miro/Canvas/Neurons/Questor", r"\b(miro|canvas|neurons|questor)\b"),
    ("TSJ", r"\btsj\b"),
    ("Microsoft 365", r"microsoft|office|outlook|excel|\be[13]\b"),
    ("Equipamentos", r"equipamento|hardware|celular|notebook|desktop|headset|tablet|aparelho|monitor|"
                     r"mouse|teclado|impressora|tonner|camera|carregador|microfone|wifi"),
    ("Acessos/Usuários (sem sistema)", r"acesso|usuario|funcionario|diretorio|senha|libera"),
]
SEM_SISTEMA = "Outros / não identificado"


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def classificar(assunto: str) -> str:
    n = norm(assunto)
    for nome, rx in SISTEMAS:
        if re.search(rx, n):
            return nome
    return SEM_SISTEMA


def parse_dt(data: str, hora: str) -> datetime | None:
    if not data or str(data).startswith("0000"):
        return None
    try:
        return datetime.strptime(f"{data} {hora or '00:00:00'}"[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def fmt(hours: float) -> str:
    return f"{hours:.1f} h" if hours < 48 else f"{hours / 24:.1f} d"


def stats(values: list[float]) -> dict:
    values = sorted(values)
    p90 = values[min(len(values) - 1, int(0.9 * len(values)))]
    return {"n": len(values), "media": st.mean(values), "mediana": st.median(values), "p90": p90}


def tabela(titulo: str, grupos: dict[str, list[float]], abertos: dict[str, int]) -> tuple[str, list[list]]:
    linhas = []
    for nome, vals in sorted(grupos.items(), key=lambda kv: -len(kv[1])):
        s = stats(vals)
        linhas.append([nome, s["n"], s["mediana"], s["media"], s["p90"], abertos.get(nome, 0)])
    out = [f"<h2>{html.escape(titulo)}</h2><table><tr><th>{html.escape(titulo.split(' por ')[-1].title())}</th>"
           "<th>Resolvidos</th><th>Mediana</th><th>Média</th><th>P90</th><th>Em aberto</th></tr>"]
    for nome, n, med, mean, p90, ab in linhas:
        out.append(f"<tr><td>{html.escape(nome)}</td><td class='n'>{n}</td><td class='n'>{fmt(med)}</td>"
                   f"<td class='n'>{fmt(mean)}</td><td class='n'>{fmt(p90)}</td><td class='n'>{ab}</td></tr>")
    out.append("</table>")
    return "".join(out), linhas


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--max", type=int, default=20000)
    ap.add_argument("--out", default="reports")
    args = ap.parse_args()

    try:
        tickets = DeskManagerClient().list_tickets("", "N", "", DEFAULT_COLUMNS, args.max)
    except DeskManagerError as exc:
        print(f"Erro: {exc}")
        return 1

    por_grupo: dict[str, list[float]] = defaultdict(list)
    por_sistema: dict[str, list[float]] = defaultdict(list)
    por_grupo_sistema: dict[str, list[float]] = defaultdict(list)
    abertos_grupo: dict[str, int] = defaultdict(int)
    abertos_sistema: dict[str, int] = defaultdict(int)
    abertos_gs: dict[str, int] = defaultdict(int)
    descartados = 0

    for t in tickets:
        grupo = t.get("NomeGrupo") or "(sem grupo)"
        sistema = classificar(t.get("Assunto", ""))
        status = t.get("NomeStatus", "")
        if status == "Resolvido":
            ini = parse_dt(t.get("DataCriacao"), t.get("HoraCriacao"))
            fim = parse_dt(t.get("DataFinalizacao"), t.get("HoraFinalizacao"))
            if not ini or not fim or fim < ini:
                descartados += 1
                continue
            h = (fim - ini).total_seconds() / 3600
            por_grupo[grupo].append(h)
            por_sistema[sistema].append(h)
            por_grupo_sistema[f"{grupo} / {sistema}"].append(h)
        elif status not in ("Cancelado",):
            abertos_grupo[grupo] += 1
            abertos_sistema[sistema] += 1
            abertos_gs[f"{grupo} / {sistema}"] += 1

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    resolvidos = sum(len(v) for v in por_grupo.values())

    partes = [
        "<!doctype html><meta charset='utf-8'><title>Tempo de resolução</title>",
        "<style>body{font:15px system-ui;max-width:980px;margin:2rem auto;padding:0 1rem;color:#222}"
        "table{border-collapse:collapse;margin:.5rem 0 1.5rem}td,th{border:1px solid #ccc;padding:4px 10px}"
        "td.n{text-align:right}th{background:#f3f3f3}small{color:#666}</style>",
        "<h1>Tempo de resolução de chamados</h1>",
        f"<p>Gerado em {datetime.now():%d/%m/%Y %H:%M} &middot; {resolvidos} resolvidos analisados "
        f"({descartados} descartados por datas inválidas) &middot; horas corridas<br>"
        "<small>Sistema inferido do Assunto. Mediana é a medida mais confiável: poucos chamados longos "
        "puxam a média.</small></p>",
    ]
    csv_rows: list[list] = []
    for titulo, grupos, abertos in [
        ("Tempo de resolução por grupo", por_grupo, abertos_grupo),
        ("Tempo de resolução por sistema", por_sistema, abertos_sistema),
        ("Tempo de resolução por grupo / sistema", por_grupo_sistema, abertos_gs),
    ]:
        html_tab, linhas = tabela(titulo, grupos, abertos)
        partes.append(html_tab)
        csv_rows += [[titulo.split(" por ", 1)[1], *l[:1], l[1], round(l[2], 1), round(l[3], 1),
                      round(l[4], 1), l[5]] for l in linhas]
    html_path = out / f"tempo_resolucao_{stamp}.html"
    csv_path = out / f"tempo_resolucao_{stamp}.csv"
    html_path.write_text("".join(partes), encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["visao", "chave", "resolvidos", "mediana_h", "media_h", "p90_h", "em_aberto"])
        w.writerows(csv_rows)

    print(f"{resolvidos} resolvidos, {descartados} descartados")
    for titulo, grupos, abertos in [("GRUPO", por_grupo, abertos_grupo), ("SISTEMA", por_sistema, abertos_sistema)]:
        print(f"\n{titulo}")
        for nome, vals in sorted(grupos.items(), key=lambda kv: -len(kv[1])):
            s = stats(vals)
            print(f"  {nome:34} n={s['n']:5} mediana={fmt(s['mediana']):>8} media={fmt(s['media']):>8} "
                  f"p90={fmt(s['p90']):>8} abertos={abertos.get(nome, 0)}")
    print(f"\n{html_path}\n{csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
