"""Comando local do Selecta 3D para as sessões do Claude Code (princ-v21, M1 da revisão de 2026-12-02).

Conversa com a janela do Selecta 3D aberta neste PC (porta e código de acesso em
%LOCALAPPDATA%\\Organizador3D\\instancia.json; Selecta aberto antes da princ-v22: código no config.json). Assim o envio e o registro passam pelo mesmo caminho da tela:
peça reconhecida pelo G-code, slots trocados sem fatiar de novo, gramas do próprio fatiado e a lista de fins.

    python PROGRAMAS/SELECTA-3D/selecta.py estado
    python PROGRAMAS/SELECTA-3D/selecta.py proxima [F23] [--arquivo CAMINHO]
    python PROGRAMAS/SELECTA-3D/selecta.py imprimir F23 [--arquivo CAMINHO] --confirmo
    python PROGRAMAS/SELECTA-3D/selecta.py trocar 2 R03          (o rolo R03 entrou no slot 2)
    python PROGRAMAS/SELECTA-3D/selecta.py pendentes
    python PROGRAMAS/SELECTA-3D/selecta.py registrar [--chave CHAVE] [--peca F23] [--falhou "motivo"] [--nota "texto"]
    python PROGRAMAS/SELECTA-3D/selecta.py diagnostico

"imprimir" só manda com --confirmo: use apenas quando o usuário pediu na conversa ("Iniciar F23").
Com --json, mostra a resposta inteira do Selecta.
"""
import argparse
import glob
import json
import os
import sys
import urllib.error
import urllib.request

PASTA_APP = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Organizador3D")


class Erro(Exception):
    pass


def copias_particulares(local=None):
    """Pastas Organizador3D particulares de apps da Microsoft Store (o app Claude, o Codex).

    Um programa aberto por um desses apps (como uma sessão do Claude rodando no PC) vê o %LOCALAPPDATA% com a
    pasta particular do app por cima: um arquivo que exista em ...\\Packages\\<app>\\LocalCache\\Local\\Organizador3D
    aparece no lugar do verdadeiro. Foi assim que, em 2026-12-03, uma sessão leu um config.json de 20/11 (criado
    quando uma sessão abriu o Selecta) e o envio deu "token inválido". O Selecta aberto pelo atalho não vê essa pasta."""
    local = local or os.environ.get("LOCALAPPDATA") or ""
    if not local:
        return []
    return sorted(glob.glob(os.path.join(local, "Packages", "*", "LocalCache", "Local", "Organizador3D")))


def conexao(pasta=PASTA_APP):
    try:
        with open(os.path.join(pasta, "instancia.json"), encoding="utf-8") as f:
            inst = json.load(f)
        porta = int(inst["porta"])
    except (OSError, ValueError, KeyError, TypeError):
        raise Erro("o Selecta 3D não está aberto neste PC (abra pelo atalho Selecta 3D e tente de novo)") from None
    token = inst.get("token")  # desde a princ-v22 o Selecta aberto grava o código aqui, a cada abertura
    if isinstance(token, str) and len(token) >= 20:
        return f"http://127.0.0.1:{porta}", token
    try:
        with open(os.path.join(pasta, "config.json"), encoding="utf-8") as f:
            token = json.load(f)["token"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Erro(f"não consegui ler o código de acesso em {pasta}\\config.json") from None
    return f"http://127.0.0.1:{porta}", token


def _dica_token(msg):
    velhas = copias_particulares()
    if not velhas:
        return msg
    return (msg + "\nEsta sessão provavelmente está lendo uma configuração velha do Selecta guardada pelo app que a "
            "abriu: " + "; ".join(velhas) + ". Peça ao usuário para renomear essa pasta (por exemplo, para "
            "Organizador3D_antigo) e tente de novo. A configuração do Selecta aberto não muda; não abra nem feche o "
            "Selecta pela sessão.")


def chamar(rota, corpo=None, base=None, token=None, prazo=200):
    if base is None:
        base, token = conexao()
    dados = None if corpo is None else json.dumps(corpo).encode("utf-8")
    req = urllib.request.Request(base + rota, data=dados, method="GET" if corpo is None else "POST",
                                 headers={"X-Token": token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=prazo) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("erro") or ""
        except (ValueError, UnicodeDecodeError):
            msg = ""
        if e.code == 403 and (not msg or "token" in msg):
            msg = _dica_token(msg or "código de acesso recusado (o Selecta foi aberto de novo? tente outra vez)")
        raise Erro(msg or f"o Selecta respondeu com erro {e.code}") from None
    except (urllib.error.URLError, OSError):
        raise Erro("o Selecta 3D não respondeu (está aberto? a porta do instancia.json é de uma cópia que já fechou?)") from None


def _min(m):
    if m is None:
        return "?"
    m = int(m)
    return f"{m // 60}h{m % 60:02d}" if m >= 60 else f"{m} min"


def texto_estado(st, plano=None):
    linhas = []
    if not st.get("online"):
        linhas.append("Kobra X: ponte desligada" + (f" ({st['erro']})" if st.get("erro") else ""))
    else:
        imp = st.get("impressora") or {}
        at = st.get("atual") or {}
        nome = at.get("peca") or at.get("gcode") or imp.get("arquivo") or ""
        if st.get("aguardando_inicio"):
            linhas.append(f"Kobra X: enviado ({nome}), esperando começar há {_min(st.get('aguardando_min'))}")
        elif imp.get("estado") in ("printing", "paused"):
            linhas.append(f"Kobra X: {'imprimindo' if imp['estado'] == 'printing' else 'pausada'} {nome}"
                          f"{' (peça provável)' if at.get('provavel') else ''}: {round((imp.get('progresso') or 0) * 100)}%"
                          + (f", camada {imp.get('camada')} de {imp.get('camadas')}" if imp.get("camadas") else "")
                          + (f", faltam ≈ {_min(st.get('restante_min'))}" if st.get("restante_min") is not None else ""))
        else:
            linhas.append(f"Kobra X: parada ({imp.get('estado') or '?'})")
        slots = st.get("slots") or []
        rs = st.get("rolos_slots") or {}
        if slots:
            linhas.append("Slots: " + "; ".join(
                f"{s['slot'] + 1} {rs.get(str(s['slot'] + 1), '?') if s.get('carregado') else 'vazio'}"
                for s in slots if s.get("slot") is not None))
    linhas += [texto_evento(e) for e in marcar_registradas(st.get("eventos") or [], plano)]
    if plano:
        linhas.append(texto_plano(plano, curto=True))
    return "\n".join(linhas)


def texto_evento(e):
    reg = e.get("registrada") or {}
    return (f"Fim pendente [{e.get('chave') or e.get('quando')}]: {e.get('resultado')} "
            f"{'+'.join(e.get('pecas') or []) or e.get('peca') or e.get('gcode') or '?'}"
            f"{' (provável)' if e.get('provavel') else ''}, {_min(e.get('minutos'))}, {e.get('quando')}"
            + (f", {sum(c.get('gramas') or 0 for c in e.get('consumo') or []):g} g" if e.get("consumo") else "")
            + (f" — dúvida: {e['duvida']}" if e.get("duvida") else "")
            + (f" — JÁ TEM REGISTRO em {reg.get('data')} ({reg.get('texto')}): não registre de novo sem o usuário "
               "dizer que foi outra impressão" if reg else ""))


def marcar_registradas(eventos, plano):
    """princ-v28: o plano diz quais fins pendentes já parecem registrados por outro caminho."""
    regs = {e.get("chave"): e.get("registrada") for e in (plano or {}).get("pendentes") or [] if e.get("registrada")}
    for e in eventos or []:
        if regs.get(e.get("chave")):
            e["registrada"] = regs[e.get("chave")]
    return eventos


def texto_plano(p, curto=False):
    if not p.get("peca"):
        return "Próxima: " + (p.get("motivo") or "nenhuma")
    linhas = [f"Próxima: {p['peca']} · {p.get('nome', '')} · {p.get('arquivo')}"
              + (f" ({p['estimativa_texto']}, {p.get('gramas')} g)" if p.get("estimativa_texto") else "")]
    if p.get("juntas"):
        linhas.append("  Na mesma mesa: " + ", ".join(p["juntas"]))
    if len(p.get("variantes") or []) > 1:
        linhas.append("  Variantes: " + " | ".join(p["variantes"]))
    for l in p.get("linhas") or []:
        linhas.append(f"  filamento {l['filamento']} ({l.get('cor') or l.get('cor_fatiado')}, {l['gramas']:g} g) → slot {l['slot']}"
                      f" {'✓ ' + l['no_slot'] if l.get('ok') else '✗ (no slot: ' + (l.get('no_slot') or 'nada') + ')'}")
    for t in p.get("trocas") or []:
        linhas.append(f"  TROCAR slot {t['slot']}: sai {t.get('sai') or 'nada'}, entra {t['entra']}"
                      f" (depois: selecta.py trocar {t['slot']} {t['entra']})")
    for v in p.get("vazios") or []:
        linhas.append(f"  CARREGAR {v.get('texto') or 'slot ' + str(v.get('slot'))} (a impressora diz que o slot está vazio)")
    usados = {str(l.get("filamento")) for l in p.get("linhas") or []}
    if p.get("mapa"):
        linhas.append("  Ordem trocada no envio: " + ", ".join(
            f"filamento {k} → slot {v}" for k, v in p["mapa"].items() if str(k) in usados))
    linhas.append("  Pode imprimir: sim" if p.get("pode_imprimir") else f"  Pode imprimir: não — {p.get('motivo')}")
    if not curto:
        for i, s in enumerate(p.get("passos") or [], 1):
            marca = "✓" if s.get("feito") else ("☐" if s.get("marcar") else "…")
            linhas.append(f"  {i}. {marca} {s['titulo']}")
    return "\n".join(linhas)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="selecta.py", description="Comando local do Selecta 3D (janela aberta neste PC).")
    p.add_argument("--json", action="store_true", help="mostra a resposta inteira")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("estado")
    a = sub.add_parser("proxima")
    a.add_argument("peca", nargs="?")
    a.add_argument("--arquivo")
    a = sub.add_parser("imprimir")
    a.add_argument("peca")
    a.add_argument("--arquivo")
    a.add_argument("--confirmo", action="store_true", help="o usuário pediu para iniciar esta peça; a mesa está limpa")
    a = sub.add_parser("trocar")
    a.add_argument("slot", type=int)
    a.add_argument("rolo", help='ID do rolo (R03) ou "" para slot vazio')
    sub.add_parser("pendentes")
    a = sub.add_parser("registrar")
    a.add_argument("--chave")
    a.add_argument("--peca")
    a.add_argument("--falhou", metavar="MOTIVO")
    a.add_argument("--nota", default="")
    a.add_argument("--confirmar-peca", action="store_true", help="confirma a peça provável ou a dada em --peca")
    sub.add_parser("diagnostico")
    args = p.parse_args(argv)
    try:
        if args.cmd == "estado":
            st = chamar("/api/impressora")
            try:
                plano = chamar("/api/proxima/plano", {})
            except Erro:
                plano = None
            r, texto = {"impressora": st, "proxima": plano}, texto_estado(st, plano)
        elif args.cmd == "proxima":
            r = chamar("/api/proxima/plano", {"peca": args.peca or "", "arquivo": args.arquivo or ""})
            texto = texto_plano(r)
        elif args.cmd == "imprimir":
            if not args.confirmo:
                plano = chamar("/api/proxima/plano", {"peca": args.peca, "arquivo": args.arquivo or ""})
                print(texto_plano(plano))
                print("\nNada foi enviado. Com o pedido do usuário e a mesa conferida, rode de novo com --confirmo.")
                return 2
            r = chamar("/api/proxima/imprimir", {"peca": args.peca, "arquivo": args.arquivo or "", "conferido": True})
            texto = (f"Enviado: {'+'.join(r.get('pecas') or [r.get('peca')])} ({r.get('arquivo')})"
                     + (f", slots {r['mapa']}" if r.get("mapa") else "")
                     + ". Esperando a Kobra X começar (aquece e nivela antes).")
        elif args.cmd == "trocar":
            r = chamar("/api/proxima/trocar", {"slot": args.slot, "rolo": args.rolo})
            texto = f"Estoque atualizado: slot {args.slot} = {args.rolo or 'vazio'}."
        elif args.cmd == "pendentes":
            st = chamar("/api/impressora")
            try:
                plano = chamar("/api/proxima/plano", {})
            except Erro:
                plano = None
            r = marcar_registradas(st.get("eventos") or [], plano)
            texto = "\n".join(texto_evento(e) for e in r) if r else "Nenhum fim pendente."
        elif args.cmd == "registrar":
            corpo = {"chave": args.chave or "", "peca": args.peca or "", "nota": args.nota,
                     "deu_certo": args.falhou is None, "motivo": args.falhou or "",
                     "confirmar_peca": bool(args.confirmar_peca)}
            r = chamar("/api/proxima/registrar", corpo)
            texto = f"Registrado: {'+'.join(r.get('pecas') or [])} {r.get('status')}, {r.get('gramas', 0):g} g."
        else:
            r = chamar("/api/impressora/diagnostico", {})
            texto = f"Diagnóstico salvo em {r.get('arquivo')} ({r.get('respondeu')} de {r.get('total')} consultas responderam)."
    except Erro as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=2) if args.json else texto)
    return 0


if __name__ == "__main__":
    sys.exit(main())
