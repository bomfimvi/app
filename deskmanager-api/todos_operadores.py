"""Levantamento de TODOS os operadores do Desk Manager (somente leitura).

Gera em reports/:
  operadores_resumo_<data>.csv    uma linha por operador (atendidos, status, tempos, abertos, como solicitante)
  operadores_resumo_<data>.html   o mesmo resumo em tabela com barras (abre no navegador)
  operadores_chamados_<data>.csv  todos os chamados atendidos, com a coluna Operador

Mesmas regras do operador.py: operador = CodOperador (atual, sem histórico de transferência);
solicitante = CodUsuario, ligado ao operador pelo e-mail no /Usuarios/lista. Tempo = horas corridas,
só Resolvido. A chave só enxerga 5 de 8 grupos, então os totais são um mínimo.

Uso:  python todos_operadores.py [--out reports]
"""
from __future__ import annotations

import argparse
import csv
import html
import statistics as st
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import requests

from desk_client import DEFAULT_COLUMNS, DeskManagerClient
from operador import EXTRA, horas, listar_operadores, nome_operador
from tempo_resolucao import classificar, fmt, norm

FECHADOS = ("Resolvido", "Cancelado")
# Equipe (GrupoPrincipal do operador) que aparece primeiro nos relatórios.
EQUIPE_EM_DESTAQUE = "Evoluções Tecnológicas"


def usuarios_por_email(client: DeskManagerClient) -> dict[str, int]:
    resp = requests.post(f"{client.base_url}/Usuarios/lista", headers={"Authorization": client._token},
                         json={"Pesquisa": "", "Ativo": "", "Colunas": {}}, timeout=client.timeout)
    resp.raise_for_status()
    out: dict[str, int] = {}
    for u in resp.json().get("root", []):
        e = (u.get("Email") or "").strip().lower()
        if e:
            out[e] = int(u["Chave"])
    return out


def escrever_html(resumo: list[list], n_sem: int, total: int, path: Path) -> None:
    """Tabela com barra por operador (verde resolvidos, cinza cancelados, laranja em aberto)."""
    mx = max((r[2] for r in resumo), default=0) or 1

    def linha(r: list) -> str:
        w = lambda n: 100 * n / mx
        barra = (f"<div class=bar><i class=r style='width:{w(r[3])}%'></i><i class=c style='width:{w(r[4])}%'></i>"
                 f"<i class=a style='width:{w(r[5])}%'></i></div>")
        return (f"<tr><td><b>{html.escape(r[0])}</b><br><small>{html.escape(str(r[1]))}</small></td>"
                f"<td class=n>{r[2]}</td><td>{barra}</td><td class=n>{r[3]}</td><td class=n>{r[5]}</td>"
                f"<td class=n>{r[9] or '-'}</td><td class=n>{r[11] if r[11] != '' else '-'}</td>"
                f"<td><small>{html.escape(r[13])}</small></td></tr>")

    # Equipes na ordem do resumo (a equipe em destaque vem primeiro), com subtotal por equipe.
    corpo: list[str] = []
    equipes: dict[str, list[list]] = {}
    for r in resumo:
        equipes.setdefault(r[1] or "(sem equipe)", []).append(r)
    for eq, membros in equipes.items():
        tot = [sum(m[i] for m in membros) for i in (2, 3, 4, 5)]
        destaque = " class=dest" if eq == EQUIPE_EM_DESTAQUE else ""
        corpo.append(f"<tr class=eq><td colspan=8><b{destaque}>{html.escape(eq)}</b> &middot; "
                     f"{len(membros)} operadores &middot; {tot[0]} atendidos &middot; {tot[1]} resolvidos "
                     f"&middot; {tot[3]} em aberto</td></tr>")
        corpo += [linha(m) for m in membros]

    pagina = f"""<!doctype html><meta charset=utf-8><title>Operadores Desk Manager</title>
<style>body{{font:15px system-ui;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#222}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ddd;padding:8px 10px;text-align:left;vertical-align:middle}}
th{{background:#f3f3f3;font-size:13px}}td.n{{text-align:right}}small{{color:#666}}
.bar{{display:flex;height:14px;min-width:220px;background:#f3f3f3}}.bar i{{display:block}}
tr.eq td{{background:#eef3fb;padding-top:14px}}b.dest{{color:#1a5fb4}}
.r{{background:#2e9e5b}}.c{{background:#aaa}}.a{{background:#e0623a}}
.leg i{{display:inline-block;width:12px;height:12px;margin:0 4px 0 14px}}</style>
<h1>Chamados por operador</h1>
<p><small>Gerado em {datetime.now():%d/%m/%Y %H:%M} &middot; {total} chamados na API</small></p>
<p class=leg><small>Barra:<i class=r></i>resolvidos<i class=c></i>cancelados<i class=a></i>em aberto</small></p>
<table><tr><th>Operador</th><th>Atendidos</th><th>Distribuição</th><th>Resolvidos</th><th>Em aberto</th>
<th>Mediana (h)</th><th>Aberto + antigo (d)</th><th>Principais sistemas</th></tr>
{''.join(corpo)}
<tr><td><b>(sem operador)</b></td><td class=n>{n_sem}</td><td></td><td></td><td class=n>{n_sem}</td><td></td><td></td><td></td></tr></table>
<p><small>Fonte: API do Desk Manager, chave com acesso a 5 de 8 grupos (totais são um mínimo).
Operador = responsável atual do chamado. Tempo em horas corridas.</small></p>"""
    path.write_text(pagina, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="reports")
    args = ap.parse_args()

    client = DeskManagerClient()
    ops = listar_operadores(client)
    tickets = client.list_tickets("", "N", "", DEFAULT_COLUMNS + EXTRA, 20000)
    por_op: dict[int, list[dict]] = defaultdict(list)
    por_usuario: dict[int, list[dict]] = defaultdict(list)
    for t in tickets:
        por_op[int(t.get("CodOperador", -1))].append(t)
        por_usuario[int(t.get("CodUsuario", -1))].append(t)
    emails = usuarios_por_email(client)
    hoje = datetime.now()

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    stamp = f"{hoje:%Y%m%d_%H%M%S}"

    def equipe(c: int) -> str:
        return ops.get(c, {}).get("GrupoPrincipal") or ""

    # Equipe em destaque primeiro; dentro de cada equipe, quem atende mais vem antes.
    cod_lista = sorted(set(ops) | {c for c in por_op if c != -1},
                       key=lambda c: (equipe(c) != EQUIPE_EM_DESTAQUE, equipe(c), -len(por_op.get(c, []))))
    resumo = []
    for cod in cod_lista:
        meus = por_op.get(cod, [])
        res = [horas(t) for t in meus if t["NomeStatus"] == "Resolvido"]
        res = [x for x in res if x is not None]
        abertos = [t for t in meus if t["NomeStatus"] not in FECHADOS]
        idades = [(hoje - datetime.strptime(t["DataCriacao"], "%Y-%m-%d")).days for t in abertos]
        op = ops.get(cod, {})
        cu = emails.get((op.get("Email") or "").strip().lower())
        feitos = por_usuario.get(cu, []) if cu is not None else []
        st_ = Counter(t["NomeStatus"] for t in meus)
        resumo.append([
            nome_operador(ops, cod), op.get("GrupoPrincipal", ""), len(meus), st_.get("Resolvido", 0),
            st_.get("Cancelado", 0), len(abertos), st_.get("Aguardando Atendimento", 0),
            st_.get("Aguardando Terceiros", 0), st_.get("Transferência", 0),
            f"{st.median(res):.1f}".replace(".", ",") if res else "",
            f"{st.mean(res):.1f}".replace(".", ",") if res else "",
            max(idades) if idades else "", f"{st.median(idades):.0f}" if idades else "",
            "; ".join(f"{s} ({n})" for s, n in Counter(classificar(t["Assunto"]) for t in meus).most_common(3)),
            len(feitos) if cu is not None else "(sem cadastro de usuário)",
        ])

    f1 = out / f"operadores_resumo_{stamp}.csv"
    with f1.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Operador", "Equipe (grupo principal)", "Atendidos", "Resolvidos", "Cancelados", "Em aberto",
                    "Aguardando atendimento", "Aguardando terceiros", "Transferência",
                    "Mediana resolução (h)", "Média resolução (h)", "Aberto mais antigo (dias)",
                    "Mediana idade abertos (dias)", "Top 3 sistemas", "Chamados como solicitante (todos os status)"])
        w.writerows(resumo)
        sem = por_op.get(-1, [])
        w.writerow(["(sem operador)", "", len(sem), 0, 0, len(sem)])

    f3 = out / f"operadores_resumo_{stamp}.html"
    escrever_html(resumo, len(por_op.get(-1, [])), len(tickets), f3)

    f2 = out / f"operadores_chamados_{stamp}.csv"
    n = 0
    with f2.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Operador", "Chamado", "Criado em", "Status", "Situação", "Grupo", "Sistema (inferido)",
                    "Assunto", "Solicitante", "Departamento", "Tempo de resolução (h)", "Idade em aberto (dias)"])
        for cod in cod_lista + [-1]:
            for t in sorted(por_op.get(cod, []), key=lambda x: (x["NomeStatus"] in FECHADOS, x["DataCriacao"])):
                fechado = t["NomeStatus"] in FECHADOS
                h = horas(t) if t["NomeStatus"] == "Resolvido" else None
                w.writerow([nome_operador(ops, cod), t["CodChamado"], t["DataCriacao"], t["NomeStatus"],
                            "Fechado" if fechado else "Em aberto", t.get("NomeGrupo", ""),
                            classificar(t.get("Assunto", "")), t.get("Assunto", ""),
                            t.get("NomeUsuario", ""), t.get("NomeDepartamento", ""),
                            "" if h is None else f"{h:.1f}".replace(".", ","),
                            "" if fechado else (hoje - datetime.strptime(t["DataCriacao"], "%Y-%m-%d")).days])
                n += 1

    print(f"{len(tickets)} chamados na API | {n} nas linhas | {len(ops)} operadores cadastrados")
    print(f"{'Operador':26}{'Atend':>6}{'Resolv':>7}{'Cancel':>7}{'Abertos':>8}{'Med.res':>10}{'Antigo(d)':>10}")
    for r in resumo:
        med = f"{r[9]} h" if r[9] else "-"
        print(f"{r[0]:26}{r[2]:>6}{r[3]:>7}{r[4]:>7}{r[5]:>8}{med:>10}{str(r[11]):>10}")
    print(f"{'(sem operador)':26}{len(por_op.get(-1, [])):>6}{'':>7}{'':>7}{len(por_op.get(-1, [])):>8}")
    print(f"\n{f1}\n{f3}\n{f2}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
