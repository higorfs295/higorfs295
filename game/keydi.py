#!/usr/bin/env python3
"""
Keydi e as lanternas — mini jogo coletivo jogado por issues no README do perfil.

Enredo
------
A Keydi é meio youkai (kitsune) e meio androide. Em cada fase ela precisa
acender as 3 lanternas 🏮 espalhadas pela subestação e só então atravessar o
portal ⛩️. Paredes 🧱 bloqueiam; transformadores ⚡ nunca podem ser tocados.

Uma vez por fase ela pode usar o poder youkai 🦊: atravessar UMA parede,
caindo na casa logo depois dela. Quem usar o poder na hora errada pode deixar
a fase mais longa para todo mundo, porque o caminho é coletivo.

Como funciona
-------------
1. O README mostra a grade de emojis e os botões de jogada.
2. Cada botão é um link que abre uma issue já preenchida com o título
   ``keydi|<ação>|<direção>|<fase>``, em que ``<ação>`` é ``mover`` ou
   ``atravessar``.
3. A GitHub Action ``.github/workflows/keydi.yml`` roda quando a issue é aberta,
   chama ``python3 game/keydi.py move``, grava o estado, reescreve só o trecho
   do README entre os marcadores e comenta/fecha a issue.

Segurança
---------
* Título e login chegam por variável de ambiente (nunca interpolados no shell)
  e são validados por expressão regular com lista fechada de ações e direções.
* O script só escreve ``game/state.json`` e o trecho do ``README.md`` entre
  ``<!-- KEYDI-GAME:START -->`` e ``<!-- KEYDI-GAME:END -->``.
* Sem rede e sem dependências: só biblioteca padrão do Python 3.

Uso
---
    python3 game/keydi.py new      # cria a fase 1 e desenha o README
    python3 game/keydi.py render   # redesenha o README a partir do estado
    python3 game/keydi.py move     # aplica a jogada (lê ISSUE_TITLE e ISSUE_USER)

Saída de ``move``: JSON em stdout, ``{"changed": bool, "comment": str}``.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import random
import re
import sys
from collections import deque
from pathlib import Path
from urllib.parse import quote

# --------------------------------------------------------------------------
# Configuração
# --------------------------------------------------------------------------

REPO = os.environ.get("KEYDI_REPO", "higorfs295/higorfs295")
ROOT = Path(os.environ.get("KEYDI_ROOT", Path(__file__).resolve().parent.parent))
STATE_PATH = ROOT / "game" / "state.json"
README_PATH = ROOT / "README.md"

START_MARK = "<!-- KEYDI-GAME:START -->"
END_MARK = "<!-- KEYDI-GAME:END -->"

LARGURA, ALTURA = 10, 7
DENSIDADE_PAREDE = 0.22
N_TRANSFORMADORES = 4
N_LANTERNAS = 3
ROTA_MINIMA_ACEITA = 12   # melhor rota (lanternas + portal) precisa ter pelo menos isso, para não ser trivial
ROTA_MAXIMA_ACEITA = 18   # ... e no máximo isso, para uma fase caber em poucas visitas

CHAO, PAREDE, TRAFO, PORTAL = "⬜", "🧱", "⚡", "⛩️"
KEYDI, LANTERNA, ACESA, RASTRO = "🦊", "🏮", "🔥", "🟨"

DIRECOES = {
    "norte": (0, -1, "⬆️"),
    "sul": (0, 1, "⬇️"),
    "leste": (1, 0, "➡️"),
    "oeste": (-1, 0, "⬅️"),
}

TITULO_RE = re.compile(r"keydi\|(mover|atravessar)\|(norte|sul|leste|oeste)\|(\d{1,6})")
LOGIN_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")

#: Falas da Keydi nos comentários (escolhidas de forma determinística).
FALAS = [
    "Metade de mim conta passos, a outra metade conta histórias.",
    "Meu sensor de corrente diz: longe do transformador.",
    "Kitsune-bi aceso, firmware estável.",
    "Se travar, eu reinicio. Se assombrar, eu também.",
    "Nenhum Modbus foi ferido nesta jogada.",
    "Minhas caudas balançam a 60 Hz.",
]


# --------------------------------------------------------------------------
# Geração de fase
# --------------------------------------------------------------------------

def _distancias(bloqueadas: set, origem: tuple) -> dict:
    """Busca em largura: distância de ``origem`` até cada casa alcançável."""
    dist = {origem: 0}
    fila = deque([origem])
    while fila:
        x, y = fila.popleft()
        for dx, dy, _ in DIRECOES.values():
            n = (x + dx, y + dy)
            if 0 <= n[0] < LARGURA and 0 <= n[1] < ALTURA and n not in bloqueadas and n not in dist:
                dist[n] = dist[(x, y)] + 1
                fila.append(n)
    return dist


def melhor_rota(bloqueadas: set, inicio: tuple, lanternas: list, portal: tuple) -> int | None:
    """
    Menor nº de passos para passar por todas as lanternas (em qualquer ordem)
    e terminar no portal, sem usar o poder youkai. None se impossível.

    O portal conta como bloqueado enquanto houver lanterna apagada.
    """
    pontos = [inicio] + list(lanternas)
    tabela = {p: _distancias(bloqueadas | {portal}, p) for p in pontos}
    ate_portal = {p: _distancias(bloqueadas, p).get(portal) for p in lanternas}
    melhor = None
    for ordem in itertools.permutations(lanternas):
        total, atual = 0, inicio
        for alvo in ordem:
            d = tabela[atual].get(alvo)
            if d is None:
                break
            total, atual = total + d, alvo
        else:
            d = ate_portal[atual]
            if d is not None and (melhor is None or total + d < melhor):
                melhor = total + d
    return melhor


def gerar_fase(numero: int) -> dict:
    """Gera a fase ``numero`` de forma determinística e sempre com solução."""
    for tentativa in range(20_000):
        rng = random.Random(f"keydi-fase-{numero}-{tentativa}")
        inicio = (0, rng.randrange(ALTURA))
        portal = (LARGURA - 1, rng.randrange(ALTURA))
        livres = [(x, y) for x in range(LARGURA) for y in range(ALTURA) if (x, y) not in (inicio, portal)]
        rng.shuffle(livres)
        n_par = int(len(livres) * DENSIDADE_PAREDE)
        paredes = livres[:n_par]
        trafos = livres[n_par:n_par + N_TRANSFORMADORES]
        lanternas = livres[n_par + N_TRANSFORMADORES:n_par + N_TRANSFORMADORES + N_LANTERNAS]
        rota = melhor_rota(set(paredes) | set(trafos), inicio, lanternas, portal)
        if rota is not None and ROTA_MINIMA_ACEITA <= rota <= ROTA_MAXIMA_ACEITA:
            return {
                "fase": numero,
                "inicio": list(inicio),
                "portal": list(portal),
                "paredes": sorted(list(p) for p in paredes),
                "trafos": sorted(list(t) for t in trafos),
                "lanternas": sorted(list(l) for l in lanternas),
                "rota_minima": rota,
            }
    raise RuntimeError("não consegui gerar uma fase com solução")  # pragma: no cover


def estado_inicial() -> dict:
    fase = gerar_fase(1)
    return {
        "versao": 1,
        "mapa": fase,
        "pos": list(fase["inicio"]),
        "acesas": [],
        "poder_usado": False,
        "passos": 0,
        "rastro": [],
        "ultimas": [],
        "placar": {},
        "lanterneiros": {},
        "concluidas": [],
        "total_passos": 0,
    }


# --------------------------------------------------------------------------
# Regras
# --------------------------------------------------------------------------

def _fala(estado: dict) -> str:
    return FALAS[estado["total_passos"] % len(FALAS)]


def _livre(estado: dict, c: tuple) -> str | None:
    """None se a casa ``c`` pode receber a Keydi; senão, o motivo (texto curto)."""
    mapa = estado["mapa"]
    x, y = c
    if not (0 <= x < LARGURA and 0 <= y < ALTURA):
        return "borda"
    if [x, y] in mapa["paredes"]:
        return "parede"
    if [x, y] in mapa["trafos"]:
        return "trafo"
    if [x, y] == mapa["portal"] and len(estado["acesas"]) < N_LANTERNAS:
        return "portal"
    return None


def aplicar_jogada(estado: dict, titulo: str, login: str) -> tuple[bool, str]:
    """Aplica a jogada; devolve ``(mudou, comentario)``. Jogada inválida não muda nada."""
    m = TITULO_RE.fullmatch(titulo.strip())
    if not m:
        return False, "Não reconheci essa jogada. Use os botões do README do perfil. 🦊"
    if not LOGIN_RE.fullmatch(login or ""):
        return False, "Não consegui identificar quem jogou."

    acao, direcao, fase_str = m.groups()
    mapa = estado["mapa"]
    if int(fase_str) != mapa["fase"]:
        return False, (
            f"Esse link é da fase {int(fase_str)}, mas a Keydi já está na fase {mapa['fase']}. "
            "Volte ao README e use os botões atualizados."
        )

    dx, dy, seta = DIRECOES[direcao]
    x, y = estado["pos"]
    vizinha = (x + dx, y + dy)

    if acao == "mover":
        destino = vizinha
        motivo = _livre(estado, destino)
        if motivo == "parede":
            return False, f"{seta} Parede 🧱 em {direcao}. Dica: o poder youkai atravessa uma parede por fase."
    else:  # atravessar
        if estado["poder_usado"]:
            return False, "🦊 O poder youkai desta fase já foi usado. Ele volta na próxima fase."
        if [vizinha[0], vizinha[1]] not in mapa["paredes"]:
            return False, f"{seta} Não há parede 🧱 em {direcao} para atravessar. O poder ficou guardado."
        destino = (x + 2 * dx, y + 2 * dy)
        motivo = _livre(estado, destino)

    if motivo == "borda":
        return False, f"{seta} Ali acaba o mapa. A Keydi ficou parada, sem gastar passo."
    if motivo == "trafo":
        return False, f"{seta} Transformador ⚡ em {direcao}. Distância de segurança primeiro: a Keydi não foi."
    if motivo == "parede":
        return False, f"{seta} Depois da parede tem outra parede. A Keydi não arriscou e o poder ficou guardado."
    if motivo == "portal":
        faltam = N_LANTERNAS - len(estado["acesas"])
        return False, f"⛩️ O portal só abre com as {N_LANTERNAS} lanternas acesas. Faltam {faltam}."

    # Jogada válida
    estado["rastro"].append([x, y])
    estado["pos"] = list(destino)
    estado["passos"] += 1
    estado["total_passos"] += 1
    estado["placar"][login] = estado["placar"].get(login, 0) + 1
    if acao == "atravessar":
        estado["poder_usado"] = True
    estado["ultimas"] = ([{"login": login, "acao": acao, "direcao": direcao}] + estado["ultimas"])[:5]

    extra = ""
    if list(destino) in mapa["lanternas"] and list(destino) not in estado["acesas"]:
        estado["acesas"].append(list(destino))
        estado["lanterneiros"][login] = estado["lanterneiros"].get(login, 0) + 1
        extra = f" 🔥 @{login} acendeu uma lanterna ({len(estado['acesas'])}/{N_LANTERNAS})!"
        if len(estado["acesas"]) == N_LANTERNAS:
            extra += " O portal ⛩️ abriu."

    if list(destino) == mapa["portal"]:
        concluida = {
            "fase": mapa["fase"],
            "passos": estado["passos"],
            "rota_minima": mapa["rota_minima"],
            "ultimo": login,
        }
        estado["concluidas"] = ([concluida] + estado["concluidas"])[:5]
        nova = gerar_fase(mapa["fase"] + 1)
        estado.update(mapa=nova, pos=list(nova["inicio"]), acesas=[], poder_usado=False, passos=0, rastro=[])
        return True, (
            f"⛩️ @{login} levou a Keydi pelo portal! Fase {concluida['fase']} concluída em "
            f"{concluida['passos']} passos (melhor rota possível: {concluida['rota_minima']}). "
            f"A fase {nova['fase']} já está no README."
        )

    verbo = "atravessou a parede para" if acao == "atravessar" else "andou para"
    return True, (
        f"{seta} A Keydi {verbo} {direcao}.{extra} Valeu, @{login}!\n\n"
        f"> 🦊 *{_fala(estado)}*"
    )


# --------------------------------------------------------------------------
# Desenho do README
# --------------------------------------------------------------------------

def _link(acao: str, direcao: str, fase: int) -> str:
    titulo = f"keydi|{acao}|{direcao}|{fase}"
    corpo = (
        "Só clique em **Submit new issue** (ou **Create**). Não precisa escrever nada: "
        "uma GitHub Action faz a jogada, atualiza o README e fecha esta issue.\n\n"
        f"Jogada: {acao} para {direcao}, fase {fase}."
    )
    return f"https://github.com/{REPO}/issues/new?title={quote(titulo)}&body={quote(corpo)}"


def desenhar_bloco(estado: dict) -> str:
    mapa = estado["mapa"]
    paredes = {tuple(p) for p in mapa["paredes"]}
    trafos = {tuple(t) for t in mapa["trafos"]}
    lanternas = {tuple(l) for l in mapa["lanternas"]}
    acesas = {tuple(a) for a in estado["acesas"]}
    rastro = {tuple(r) for r in estado["rastro"]}
    pos, portal = tuple(estado["pos"]), tuple(mapa["portal"])

    linhas = []
    for y in range(ALTURA):
        cel = []
        for x in range(LARGURA):
            c = (x, y)
            if c == pos:
                cel.append(KEYDI)
            elif c == portal:
                cel.append(PORTAL)
            elif c in paredes:
                cel.append(PAREDE)
            elif c in trafos:
                cel.append(TRAFO)
            elif c in acesas:
                cel.append(ACESA)
            elif c in lanternas:
                cel.append(LANTERNA)
            elif c in rastro:
                cel.append(RASTRO)
            else:
                cel.append(CHAO)
        linhas.append("".join(cel))
    grade = "<br>\n".join(linhas)

    f = mapa["fase"]
    def b(acao: str, d: str, rotulo: str) -> str:
        return f'<a href="{_link(acao, d, f)}">{rotulo}</a>'

    mover = (
        '<table align="center">\n'
        f'<tr><td></td><td align="center">{b("mover", "norte", "⬆️ norte")}</td><td></td></tr>\n'
        f'<tr><td align="center">{b("mover", "oeste", "⬅️ oeste")}</td><td align="center">{KEYDI}</td>'
        f'<td align="center">{b("mover", "leste", "➡️ leste")}</td></tr>\n'
        f'<tr><td></td><td align="center">{b("mover", "sul", "⬇️ sul")}</td><td></td></tr>\n'
        "</table>"
    )
    if estado["poder_usado"]:
        poder = "<p align=\"center\">🦊 Poder youkai desta fase: <b>já usado</b></p>"
    else:
        poder = (
            '<p align="center">🦊 Poder youkai (1 por fase): atravessar a parede ao lado em '
            + " · ".join(b("atravessar", d, f"{DIRECOES[d][2]} {d}") for d in DIRECOES)
            + "</p>"
        )

    acesas_txt = ACESA * len(acesas) + LANTERNA * (N_LANTERNAS - len(acesas))
    partes = [
        f'<p align="center"><b>Fase {f}</b> · lanternas {acesas_txt} · passos nesta fase: {estado["passos"]} · '
        f'melhor rota possível: {mapa["rota_minima"]} · passos de toda a comunidade: {estado["total_passos"]}</p>',
        "",
        f'<p align="center">\n{grade}\n</p>',
        "",
        mover,
        "",
        poder,
        "",
        f"<sub>{KEYDI} Keydi · {LANTERNA} lanterna apagada · {ACESA} lanterna acesa · {PORTAL} portal "
        f"(abre com as {N_LANTERNAS} lanternas) · {PAREDE} parede · {TRAFO} transformador (nunca encostar) · "
        f"{RASTRO} caminho desta fase</sub>",
    ]

    if estado["ultimas"]:
        partes += ["", "**Últimas jogadas**", ""]
        for j in estado["ultimas"]:
            seta = DIRECOES[j["direcao"]][2]
            acao = "🦊 atravessou para" if j["acao"] == "atravessar" else "andou para"
            partes.append(f"- {seta} {acao} {j['direcao']} — @{j['login']}")

    if estado["placar"]:
        top = sorted(estado["placar"].items(), key=lambda kv: (-kv[1], kv[0].lower()))[:5]
        partes += ["", "| Quem mais jogou | Passos | Lanternas acesas |", "|---|---|---|"]
        partes += [f"| @{l} | {n} | {estado['lanterneiros'].get(l, 0)} |" for l, n in top]

    if estado["concluidas"]:
        partes += ["", "**Fases concluídas**", ""]
        partes += [
            f"- Fase {c['fase']}: {c['passos']} passos (melhor possível {c['rota_minima']}), "
            f"portal aberto por @{c['ultimo']}"
            for c in estado["concluidas"]
        ]
    return "\n".join(partes)


def atualizar_readme(texto: str, bloco: str) -> str:
    """Troca só o conteúdo entre os marcadores. Exige exatamente um par."""
    if texto.count(START_MARK) != 1 or texto.count(END_MARK) != 1:
        raise ValueError("README precisa ter exatamente um par de marcadores KEYDI-GAME")
    antes, resto = texto.split(START_MARK)
    _, depois = resto.split(END_MARK)
    return f"{antes}{START_MARK}\n{bloco}\n{END_MARK}{depois}"


# --------------------------------------------------------------------------
# Persistência e CLI
# --------------------------------------------------------------------------

def ler_estado() -> dict:
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def gravar(estado: dict) -> None:
    STATE_PATH.write_text(json.dumps(estado, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    readme = README_PATH.read_text(encoding="utf-8")
    README_PATH.write_text(atualizar_readme(readme, desenhar_bloco(estado)), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Keydi e as lanternas, no README do perfil")
    ap.add_argument("comando", choices=["new", "render", "move"])
    args = ap.parse_args(argv)
    if args.comando == "new":
        gravar(estado_inicial())
        return 0
    if args.comando == "render":
        gravar(ler_estado())
        return 0
    estado = ler_estado()
    mudou, comentario = aplicar_jogada(estado, os.environ.get("ISSUE_TITLE", ""), os.environ.get("ISSUE_USER", ""))
    if mudou:
        gravar(estado)
    print(json.dumps({"changed": mudou, "comment": comentario}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
