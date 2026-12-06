"""Levantamento de um operador do Desk Manager (chamados atendidos, tempos, carga).

O operador de cada chamado vem do campo CodOperador (-1 = sem operador); o
nome vem de /Operadores/lista. Gera dois CSVs: os chamados ATENDIDOS pela pessoa
(operador) e os que ela ABRIU (solicitante, NomeUsuario). São conjuntos diferentes.

Uso:  python operador.py Diogo           # busca por nome (parte do nome)
      python operador.py Diogo --out reports
      python operador.py Diogo --complemento extras.json   # soma chamados de grupos que a chave não vê
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import requests

from desk_client import DEFAULT_COLUMNS, DeskManagerClient
from tempo_resolucao import classificar, fmt, norm, parse_dt

EXTRA = ["CodOperador", "CodUsuario"]


def listar_operadores(client: DeskManagerClient) -> dict[int, dict]:
    client.authenticate() if not client._token else None
    resp = requests.post(
        f"{client.base_url}/Operadores/lista",
        headers={"Authorization": client._token},
        json={"Pesquisa": "", "Ativo": "", "Colunas": {}},
        timeout=client.timeout,
    )
    resp.raise_for_status()
    return {int(o["Chave"]): o for o in resp.json()["root"]}


def horas(t: dict) -> float | None:
    ini = parse_dt(t.get("DataCriacao"), t.get("HoraCriacao"))
    fim = parse_dt(t.get("DataFinalizacao"), t.get("HoraFinalizacao"))
    if not ini or not fim or fim < ini:
        return None
    return (fim - ini).total_seconds() / 3600


def resumo_tempos(vals: list[float]) -> str:
    if not vals:
        return "-"
    vals = sorted(vals)
    p90 = vals[min(len(vals) - 1, int(0.9 * len(vals)))]
    return f"mediana {fmt(st.median(vals))} | média {fmt(st.mean(vals))} | p90 {fmt(p90)}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("nome", help="parte do nome do operador, ex.: Diogo")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--complemento", type=Path, default=None,
                    help="JSON com chamados que a chave não enxerga (grupos sem acesso), p/ somar na visão "
                         "de solicitante. Campos: codigo,status,criacao,solicitante,responsavel,grupo,assunto")
    args = ap.parse_args()

    client = DeskManagerClient()
    ops = listar_operadores(client)
    achados = [(k, o) for k, o in ops.items()
               if norm(args.nome) in norm(f"{o.get('Nome','')} {o.get('Sobrenome','')}")]
    if not achados:
        print("Nenhum operador com esse nome. Disponíveis:", ", ".join(o["Nome"] for o in ops.values()))
        return 1
    if len(achados) > 1:
        print("Mais de um operador; refine o nome:",
              ", ".join(f"{o['Nome']} {o['Sobrenome']} (cód. {k})" for k, o in achados))
        return 1
    cod, op = achados[0]
    nome = f"{op['Nome']} {op['Sobrenome']}"

    tickets = client.list_tickets("", "N", "", DEFAULT_COLUMNS + EXTRA, 20000)
    cod_usuario = chave_usuario(client, op)
    por_op: dict[int, list[dict]] = defaultdict(list)
    for t in tickets:
        por_op[int(t.get("CodOperador", -1))].append(t)
    meus = por_op.get(cod, [])
    Path(args.out).mkdir(exist_ok=True)

    print(f"OPERADOR: {nome} (código {cod}) | grupo principal: {op.get('GrupoPrincipal')} | OnOff: {op.get('OnOff')}")
    print(f"Chamados atendidos: {len(meus)} de {len(tickets)} ({100*len(meus)/len(tickets):.1f}%)")
    print("AVISO: a chave só enxerga 5 de 8 grupos (Field Dados, Projeto e SIG vazios); totais são um mínimo.")
    if not meus:
        visao_solicitante(tickets, ops, nome, cod_usuario, args.complemento, Path(args.out))
        return 0
    datas = sorted(t["DataCriacao"] for t in meus)
    print(f"Primeiro chamado criado: {datas[0]} | último: {datas[-1]}")

    print("\nStatus:", dict(Counter(t["NomeStatus"] for t in meus).most_common()))
    print("Grupo:", dict(Counter(t["NomeGrupo"] for t in meus).most_common()))
    print("Sistema (inferido):", dict(Counter(classificar(t["Assunto"]) for t in meus).most_common()))
    print("Forma de solicitação:", dict(Counter(t["NomeSolicitacao"] for t in meus).most_common()))
    print("Por mês:", dict(sorted(Counter(t["DataCriacao"][:7] for t in meus).items())))
    print("Principais solicitantes:", Counter(t["NomeUsuario"] for t in meus).most_common(6))
    print("Departamentos:", Counter(t["NomeDepartamento"] for t in meus).most_common(5))

    res = [t for t in meus if t["NomeStatus"] == "Resolvido"]
    h = [x for x in (horas(t) for t in res) if x is not None]
    print(f"\nResolvidos: {len(res)} | tempo de resolução: {resumo_tempos(h)}")
    por_sis: dict[str, list[float]] = defaultdict(list)
    for t in res:
        x = horas(t)
        if x is not None:
            por_sis[classificar(t["Assunto"])].append(x)
    for s, v in sorted(por_sis.items(), key=lambda kv: -len(kv[1])):
        print(f"  {s:34} n={len(v):3}  {resumo_tempos(v)}")

    abertos = [t for t in meus if t["NomeStatus"] not in ("Resolvido", "Cancelado")]
    hoje = datetime.now()
    print(f"\nEm aberto agora: {len(abertos)}")
    for t in sorted(abertos, key=lambda x: x["DataCriacao"]):
        idade = (hoje - datetime.strptime(t["DataCriacao"], "%Y-%m-%d")).days
        print(f"  {t['CodChamado']} | {idade:3}d | {t['NomeStatus']:<22} | {t['NomeGrupo']:<12} | {t['Assunto'][:60]}")

    print("\nComparativo entre operadores (resolvidos / mediana / em aberto):")
    for c2, lst in sorted(por_op.items(), key=lambda kv: -len(kv[1])):
        n2 = "(sem operador)" if c2 == -1 else f"{ops[c2]['Nome']} {ops[c2]['Sobrenome']}" if c2 in ops else f"cód. {c2}"
        r2 = [x for x in (horas(t) for t in lst if t["NomeStatus"] == "Resolvido") if x is not None]
        ab2 = sum(1 for t in lst if t["NomeStatus"] not in ("Resolvido", "Cancelado"))
        marca = " <==" if c2 == cod else ""
        print(f"  {n2:24} total={len(lst):5} resolvidos={len(r2):5} mediana={fmt(st.median(r2)) if r2 else '-':>8} abertos={ab2}{marca}")

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    path = out / f"operador_{norm(op['Nome'])}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    cols = ["Chamado", "Criado em", "Hora criação", "Status", "Situação", "Grupo", "Sistema (inferido)",
            "Assunto", "Solicitante", "Departamento", "Local", "Forma de solicitação",
            "Finalizado em", "Tempo de resolução (h)", "Idade em aberto (dias)"]
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(cols)
        for t in sorted(meus, key=lambda x: (x["NomeStatus"] in ("Resolvido", "Cancelado"), x["DataCriacao"])):
            fechado = t["NomeStatus"] in ("Resolvido", "Cancelado")
            h_res = horas(t) if t["NomeStatus"] == "Resolvido" else None
            idade = "" if fechado else (hoje - datetime.strptime(t["DataCriacao"], "%Y-%m-%d")).days
            w.writerow([
                t["CodChamado"], t["DataCriacao"], t.get("HoraCriacao", ""), t["NomeStatus"],
                "Fechado" if fechado else "Em aberto", t["NomeGrupo"], classificar(t["Assunto"]),
                t["Assunto"], t["NomeUsuario"], t["NomeDepartamento"], t["NomeLocal"],
                t["NomeSolicitacao"], "" if str(t["DataFinalizacao"]).startswith("0000") else t["DataFinalizacao"],
                "" if h_res is None else f"{h_res:.1f}".replace(".", ","), idade,
            ])
    print(f"\nCSV com os {len(meus)} chamados: {path}")
    visao_solicitante(tickets, ops, nome, cod_usuario, args.complemento, out)
    return 0


def nome_operador(ops: dict[int, dict], cod: int) -> str:
    if cod == -1:
        return "(na fila)"
    o = ops.get(cod)
    return f"{o['Nome']} {o['Sobrenome']}" if o else f"cód. {cod}"


def chave_usuario(client: DeskManagerClient, op: dict) -> int | None:
    """Chave do cadastro de USUÁRIO (solicitante) da pessoa. Operador e usuário são cadastros separados:
    liga pelo e-mail; sem e-mail igual, só aceita se houver um único usuário com o primeiro nome."""
    resp = requests.post(
        f"{client.base_url}/Usuarios/lista",
        headers={"Authorization": client._token},
        json={"Pesquisa": op["Nome"], "Ativo": "", "Colunas": {}},
        timeout=client.timeout,
    )
    resp.raise_for_status()
    usuarios = resp.json().get("root", [])
    email = (op.get("Email") or "").strip().lower()
    por_email = [u for u in usuarios if email and (u.get("Email") or "").strip().lower() == email]
    if len(por_email) == 1:
        return int(por_email[0]["Chave"])
    mesmo_nome = [u for u in usuarios if norm(u.get("Nome", "")) == norm(op["Nome"])]
    return int(mesmo_nome[0]["Chave"]) if len(mesmo_nome) == 1 else None


def visao_solicitante(tickets: list[dict], ops: dict[int, dict], nome: str, cod_usuario: int | None,
                      complemento: Path | None, out: Path) -> None:
    """Chamados abertos PELA pessoa (CodUsuario), com os que a chave não enxerga via --complemento.

    NomeUsuario vem só com o primeiro nome ("Diogo"), por isso o vínculo é pelo código do usuário.
    """
    alvo = norm(nome)
    if cod_usuario is None:
        print("\nNão achei um único cadastro de usuário (solicitante) para essa pessoa; visão de solicitante "
              "usará só o complemento.")
    linhas: list[dict] = []
    for t in tickets:
        if cod_usuario is not None and str(t.get("CodUsuario")) == str(cod_usuario):
            linhas.append({
                "codigo": t["CodChamado"], "status": t["NomeStatus"], "grupo": t["NomeGrupo"],
                "data": t["DataCriacao"], "hora": t.get("HoraCriacao", ""),
                "assunto": t["Assunto"], "resp": nome_operador(ops, int(t.get("CodOperador", -1))),
                "horas": horas(t) if t["NomeStatus"] == "Resolvido" else None, "fonte": "API",
            })
    n_api = len(linhas)
    if complemento:
        vistos = {l["codigo"] for l in linhas}
        for r in json.loads(complemento.read_text(encoding="utf-8")):
            if r["codigo"] in vistos or norm(r.get("solicitante", "")) not in (alvo, norm(nome.split()[0])):
                continue
            data, _, hora = r["criacao"].partition(" ")
            linhas.append({
                "codigo": r["codigo"], "status": r["status"], "grupo": r["grupo"], "data": data,
                "hora": hora, "assunto": r["assunto"], "resp": r["responsavel"], "horas": None,
                "fonte": "Excel (fora da API)",
            })

    print(f"\n=== {nome} como SOLICITANTE: {len(linhas)} chamados ({n_api} na API, "
          f"{len(linhas) - n_api} só no complemento) ===")
    print("Status:", dict(Counter(l["status"] for l in linhas).most_common()))
    print("Grupo:", dict(Counter(l["grupo"] for l in linhas).most_common()))
    print("Atendido por:", dict(Counter(l["resp"] for l in linhas).most_common()))
    print("Sistema (inferido):", dict(Counter(classificar(l["assunto"]) for l in linhas).most_common()))
    print("Por mês:", dict(sorted(Counter(l["data"][:7] for l in linhas).items())))
    h = [l["horas"] for l in linhas if l["horas"] is not None]
    print(f"Resolvidos com tempo na API: {len(h)} | {resumo_tempos(h)}")

    hoje = datetime.now()
    path = out / f"solicitante_{norm(nome.split()[0])}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Chamado", "Criado em", "Hora criação", "Status", "Situação", "Grupo", "Sistema (inferido)",
                    "Assunto", "Atendido por", "Tempo de resolução (h)", "Idade em aberto (dias)", "Fonte"])
        for l in sorted(linhas, key=lambda x: (x["status"] in ("Resolvido", "Cancelado"), x["data"])):
            fechado = l["status"] in ("Resolvido", "Cancelado")
            idade = "" if fechado else (hoje - datetime.strptime(l["data"], "%Y-%m-%d")).days
            w.writerow([l["codigo"], l["data"], l["hora"], l["status"], "Fechado" if fechado else "Em aberto",
                        l["grupo"], classificar(l["assunto"]), l["assunto"], l["resp"],
                        "" if l["horas"] is None else f"{l['horas']:.1f}".replace(".", ","), idade, l["fonte"]])
    print(f"CSV com os {len(linhas)} chamados abertos por {nome}: {path}")


if __name__ == "__main__":
    sys.exit(main())
