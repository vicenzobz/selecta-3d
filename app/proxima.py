"""Próxima impressão (princ-v21, M1 e M5 da revisão de 2026-12-02).

Um caminho só para mandar imprimir e registrar, usado por três telas:

- a aba "Próxima impressão" da janela do Selecta (quem imprime usa no lugar das páginas passo_a_passo/*.html);
- o app do celular, só na rede de casa (decisão do usuário em 03/12);
- o comando local das sessões do Claude (`selecta.py imprimir F23`), pela janela do PC.

Os passos saem da fila (a primeira peça fatiada, na ordem da fila, que já está organizada por rolo), do fatiado
(filamentos e gramas do slice_info) e dos rolos que o estoque diz estarem em cada slot (coluna Local). A troca de
filamento é calculada (M2): o fatiado não precisa ser refeito quando só muda o slot, porque o envio troca T0–T3.
"""
import logging
import os
import re
import threading

from .dados import (ARQ_ESTOQUE, ARQ_FILA, ARQ_IMPRESSOES, ErroConflito, ErroDados, formatar_minutos,
                    formatar_numero, hoje)
from .kxbridge import (ATIVOS, FILA_FIM, TROCA_MIN, fatiados_da_linha, filamentos_do_arquivo, info_do_fatiado,
                       mapa_automatico)

log = logging.getLogger("organizador")

# status em que a peça entra na lista de "próximas" (com fatiado que existe no PC)
STATUS_PROXIMA = ("fatiado", "pronto para fatiar", "imprimindo")
# decisão de 2026-12-03 (1ª camada dos cavaletes F26): álcool como sempre; detergente só se a 1ª camada voltar a falhar
PASSO_LIMPAR = ("Passe álcool isopropílico na chapa e deixe secar, sem pôr os dedos na área de impressão (gordura "
                "solta a peça). Se a 1ª camada da última mesa saiu com falha nas bordas, rode antes o nivelamento "
                "automático completo pela tela da Kobra X; detergente só se voltar a falhar.")


def texto_temperaturas(temps):
    """M6: "Mesa 60 °C (lida 59,8 °C), bico 220 °C na 1ª camada." a partir do evento de fim."""
    c1 = (temps or {}).get("c1") or {}
    if not c1:
        return ""
    partes = []
    if c1.get("mesa_alvo"):
        lida = c1.get("mesa")
        partes.append(f"mesa {formatar_numero(round(float(c1['mesa_alvo'])))} °C"
                      + (f" (lida {formatar_numero(round(float(lida), 1))} °C)" if lida else ""))
    if c1.get("bico_alvo"):
        partes.append(f"bico {formatar_numero(round(float(c1['bico_alvo'])))} °C")
    return ("Na 1ª camada: " + ", ".join(partes) + ".") if partes else ""


def _o_que_carregar(l, sem_cor=False):
    """Texto do tipo "o verde escuro (R09) no slot 1" para uma linha do mapa. Fatiado sem a cor do rolo: a cor da
    linha é um palpite pela cor do perfil, então diz só o número do filamento."""
    oque = (f"o {l['cor']} ({l['rolo']})" if l.get("cor") and l.get("rolo") and not sem_cor
            else f"o filamento {l['filamento']} da peça")
    return f"{oque} no slot {l['slot']}"


def _texto_registro(reg):
    """"concluído, 3h40, 23,07 g" de uma linha de impressoes.md."""
    partes = [reg.get("Resultado") or "", reg.get("Tempo real") or "",
              f"{reg['Gramas']} g" if reg.get("Gramas") else ""]
    return ", ".join(p for p in partes if p)


class Proxima:
    def __init__(self, repo, kx):
        self.repo = repo
        self.kx = kx
        # princ-v28: um registro de cada vez. Dois toques em "Deu certo", ou o celular e o PC juntos, não registram
        # o mesmo fim duas vezes: o segundo já encontra o fim fora da lista.
        self._trava = threading.Lock()

    # ------------------------------------------------------------ leitura
    def _fila(self):
        return self.repo._doc(ARQ_FILA).tabela("Fila").registros()

    def _rolos(self):
        try:
            return self.repo._doc(ARQ_ESTOQUE).tabela("Filamentos").registros()
        except Exception:  # noqa: BLE001
            return []

    def _existe(self, rel):
        try:
            return os.path.isfile(self.repo.caminho_seguro(rel))
        except ErroDados:
            return False

    def _registros(self):
        try:
            return self.repo._doc(ARQ_IMPRESSOES).tabela("Impressões").registros()
        except Exception:  # noqa: BLE001
            return []

    def ja_registrada(self, ev, fila=None, registros=None):
        """princ-v28 (revisão de 2026-12-09): o fim `ev` parece já ter sido registrado por outro caminho (a janela da
        fila, outra tela, uma sessão)? Sim quando a peça dele está concluída ou falhou e tem registro em impressoes.md
        com data do dia do fim ou depois. Devolve esse registro, ou None. A F24 (03/12) e a F64 (07/12) foram
        registradas de novo pelo botão "Deu certo" porque o fim continuava na lista. Mandar a peça de novo pelo
        Selecta volta o status para "imprimindo", e uma impressão começada na tela da impressora de uma peça já
        registrada chega sem peça; nos dois casos o fim novo não cai aqui. Pode errar só quando a mesma peça foi
        impressa duas vezes e só uma foi registrada: por isso a tela pergunta, em vez de tirar o fim sozinha."""
        peca, dia = ev.get("peca"), str(ev.get("data") or "")
        if not peca or ev.get("provavel") or not dia or ev.get("resultado") == "não começou":
            return None
        r = next((x for x in (fila if fila is not None else self._fila()) if x.get("ID") == peca), None)
        if not r or r.get("Status") not in FILA_FIM:
            return None
        regs = [x for x in (registros if registros is not None else self._registros())
                if x.get("Peça") == peca and str(x.get("Data") or "") >= dia and x.get("Resultado") != "anulado"]
        return regs[-1] if regs else None

    def candidatas(self, fila=None):
        """Peças que podem ir para a impressora agora: não terminadas, com fatiado no PC, na ordem da fila."""
        saida = []
        for r in fila if fila is not None else self._fila():
            if r.get("Status") in FILA_FIM or r.get("Status") not in STATUS_PROXIMA:
                continue
            fat = [c for c in fatiados_da_linha(r) if self._existe(c)]
            if fat:
                saida.append({"id": r.get("ID"), "peca": r.get("Peça") or "", "status": r.get("Status") or "",
                              "cores": r.get("Filamento/cor") or "", "fatiados": fat})
        return saida

    def plano(self, peca=None, arquivo=None, estado=None):
        """Tudo o que a tela precisa para mostrar os passos da próxima impressão."""
        st = estado or self.kx.estado()
        fila = self._fila()
        cands = self.candidatas(fila)
        imp = st.get("impressora") or {}
        ocupada = bool(st.get("online")) and (imp.get("estado") in ATIVOS or bool(st.get("aguardando_inicio")))
        atual = st.get("atual") or {}
        pendentes = [e for e in st.get("eventos") or [] if e.get("resultado") != "não começou"]
        regs = self._registros() if pendentes else []
        # a peça: a pedida; senão, se a impressora está ocupada, a que ela imprime; senão a primeira "fatiado"
        escolhida = next((c for c in cands if c["id"] == peca), None) if peca else None
        if peca and not escolhida:
            raise ErroDados(f"{peca} não tem fatiado no PC ou já foi impressa")
        if not escolhida:
            escolhida = next((c for c in cands if c["status"] == "fatiado"
                              and not (ocupada and c["id"] in (atual.get("pecas") or [atual.get("peca")]))), None)
        base = {"candidatas": [{k: c[k] for k in ("id", "peca", "status", "cores")} for c in cands],
                "online": bool(st.get("online")), "ocupada": ocupada, "estado": imp.get("estado") or "",
                "progresso": imp.get("progresso") or 0, "camada": imp.get("camada"), "camadas": imp.get("camadas"),
                "restante_min": st.get("restante_min"), "decorrido_min": st.get("decorrido_min"),
                "imprimindo": {"peca": atual.get("peca") or "", "pecas": atual.get("pecas") or [],
                               "gcode": atual.get("gcode") or imp.get("arquivo") or ""} if ocupada else None,
                "aguardando_inicio": bool(st.get("aguardando_inicio")),
                "pendentes": [self._pendente(e, fila, regs) for e in pendentes],
                "slots": st.get("slots") or [], "rolos_slots": st.get("rolos_slots") or {}}
        # princ-v28: fim que já foi registrado por outro caminho aparece com "Tirar da lista" e não trava o envio
        bloqueiam = [e for e in base["pendentes"] if not e.get("registrada")]
        if not escolhida:
            na_impressora = set(atual.get("pecas") or [atual.get("peca")]) if ocupada else set()
            outras = [c for c in cands if c["id"] not in na_impressora]
            base.update(peca=None, pode_imprimir=False,
                        motivo="Nenhuma outra peça fatiada esperando na fila." if na_impressora and not outras else
                        "Não há peça fatiada esperando na fila." if not outras else
                        "Nenhuma peça da fila está com status fatiado: escolha uma na lista ou fatie antes.",
                        passos=self._passos(base, None))
            return base
        variantes = escolhida["fatiados"]
        arquivo = arquivo if arquivo in variantes else variantes[0]
        caminho = self.repo.caminho_seguro(arquivo)
        fios = filamentos_do_arquivo(caminho)
        slots = st.get("slots") or []
        carregados = {s["slot"] + 1 for s in slots if s.get("carregado") and s.get("slot") is not None} if slots else None
        m = mapa_automatico(fios, st.get("rolos_slots") or {}, self._rolos(), carregados)
        info = info_do_fatiado(caminho)
        juntas = [r.get("ID") for r in fila if r.get("ID") != escolhida["id"] and r.get("Status") not in FILA_FIM
                  and arquivo in fatiados_da_linha(r)]
        prev = info["previsao_s"]
        estimativa = round(prev / 60 + TROCA_MIN * info["trocas"]) if prev else None
        # slot que a impressão usa, sem troca pedida, que a impressora diz estar vazio: o passo 5 pede para carregar
        # (F27 em 2026-12-03: slot 1 vazio e o passo dizia "não precisa trocar nada")
        com_troca = {t["slot"] for t in m["trocas"]}
        vazios = [l for l in m["linhas"] if l["slot"] not in com_troca and l["filamento"] not in m["faltam"]
                  and carregados is not None and l["slot"] not in carregados]
        motivo = ""
        if not st.get("online"):
            motivo = "A ponte da Kobra X está desligada: ligue no cartão da Kobra X, no Painel."
        elif ocupada:
            motivo = "A Kobra X está ocupada: espere a impressão de agora terminar."
        elif bloqueiam:
            motivo = "Registre antes a impressão que terminou (passo 2)."
        elif m["faltam"]:
            motivo = "Não achei no estoque um rolo para " + ", ".join(f"o filamento {f}" for f in m["faltam"]) + "."
        elif m["trocas"]:
            motivo = "Faça a troca de filamento do passo 5 e marque \"Já troquei\"."
        elif vazios:
            motivo = ("Carregue " + " e ".join(_o_que_carregar(l, m["sem_cor"]) for l in vazios)
                      + " e espere a impressora reconhecer.")
        base.update({
            "peca": escolhida["id"], "nome": escolhida["peca"], "cores": escolhida["cores"], "status": escolhida["status"],
            "arquivo": arquivo, "variantes": variantes, "juntas": juntas, "filamentos": fios,
            "mapa": m["mapa"], "linhas": m["linhas"], "trocas": m["trocas"], "faltam": m["faltam"], "sem_cor": m["sem_cor"],
            "vazios": [{"slot": l["slot"], "rolo": l["rolo"], "cor": l["cor"], "filamento": l["filamento"],
                        "texto": _o_que_carregar(l, m["sem_cor"])} for l in vazios],
            "gramas": round(sum(f["gramas"] for f in fios), 1), "previsao_min": round(prev / 60) if prev else None,
            "trocas_cor": info["trocas"], "estimativa_min": estimativa,
            "estimativa_texto": formatar_minutos(estimativa) if estimativa else "",
            "pode_imprimir": not motivo, "motivo": motivo,
        })
        base["passos"] = self._passos(base, escolhida)
        return base

    def _pendente(self, e, fila, regs):
        """O que a tela mostra de um fim pendente; "registrada" quando ele parece já registrado por outro caminho."""
        d = {k: e.get(k) for k in ("chave", "resultado", "peca", "pecas", "provavel", "sugeridas", "gcode", "arquivo",
                                   "minutos", "quando", "consumo", "duvida", "progresso", "temps", "foto", "data")}
        reg = self.ja_registrada(e, fila, regs)
        if reg:
            d["registrada"] = {"data": reg.get("Data") or "", "texto": _texto_registro(reg)}
        return d

    @staticmethod
    def _passos(p, escolhida):
        """Os passos na ordem de quem imprime. "auto": o Selecta sabe sozinho se está feito; "marcar": a pessoa marca."""
        ocupada, pend = p["ocupada"], [e for e in p["pendentes"] if not e.get("registrada")]
        passos = [
            {"id": "esperar", "titulo": "Espere a impressão de agora terminar", "auto": True, "feito": not ocupada},
            {"id": "registrar", "titulo": "Registre a impressão que terminou", "auto": True, "feito": not pend},
            {"id": "tirar", "titulo": "Tire as peças da mesa",
             "texto": "Espere a mesa esfriar um pouco: as peças soltam sozinhas ao flexionar a chapa. "
                      "A torrezinha de purga pode ir para o lixo.", "marcar": True},
            {"id": "limpar", "titulo": "Limpe a mesa", "texto": PASSO_LIMPAR, "marcar": True},
        ]
        if escolhida:
            trocas, faltam, vazios = p.get("trocas") or [], p.get("faltam") or [], p.get("vazios") or []
            slots = sorted({t["slot"] for t in trocas} | {v["slot"] for v in vazios})
            if slots:
                carregar = all(not t.get("sai") for t in trocas)
                titulo = (("Carregue" if carregar else "Troque") + " o filamento" + (" dos slots " if len(slots) > 1 else " do slot ")
                          + " e ".join(map(str, slots)))
            elif faltam:
                titulo = "Falta rolo no estoque para o filamento " + " e ".join(map(str, faltam))
            else:
                titulo = "Confira os filamentos (não precisa trocar nada)"
            passos.append({"id": "filamentos", "auto": True, "feito": not (trocas or faltam or vazios), "titulo": titulo})
            passos.append({"id": "imprimir", "titulo": "Mandar imprimir", "auto": True, "feito": False})
        return passos

    # ------------------------------------------------------------ ações
    def trocar(self, slot, rolo):
        """Quem imprime trocou o rolo do slot (botão "Já troquei"): o estoque passa a dizer isso."""
        self.kx.ligar_rolo(slot, rolo)
        return {"ok": True}

    def imprimir(self, peca, arquivo=None, conferido=False):
        """Manda a próxima peça com o mapa automático de slots. Recusa se algum passo automático não estiver feito."""
        if not conferido:
            raise ErroDados("marque que a mesa está limpa e as peças foram tiradas antes de imprimir")
        p = self.plano(peca, arquivo)
        if not p.get("peca"):
            raise ErroDados(p.get("motivo") or "nenhuma peça para imprimir")
        if not p["pode_imprimir"]:
            raise ErroDados(p["motivo"])
        r = self.kx.imprimir(p["arquivo"], p["peca"], p["mapa"])
        log.info("próxima impressão: %s (%s) enviada%s", p["peca"], p["arquivo"],
                 f" com os slots {p['mapa']}" if p["mapa"] else "")
        return {**r, "arquivo": p["arquivo"], "estimativa_texto": p.get("estimativa_texto", "")}

    def registrar(self, chave=None, peca=None, deu_certo=True, motivo="", nota="", consumo=None, confirmar_peca=False):
        """Registra um fim pendente com o que o próprio fatiado diz (gramas por rolo do slot), na data do fim.
        peca: a peça certa quando o Selecta não sabia ou só achou uma provável (confirmar_peca=True)."""
        with self._trava:
            return self._registrar(chave, peca, deu_certo, motivo, nota, consumo, confirmar_peca)

    def registrar_pela_janela(self, d):
        """A janela "Registrar" (rota /api/fila/registrar), princ-v28. Com `chave` (aberta por um fim da Kobra X):
        recusa se esse fim já saiu da lista, ou se parece já registrado por outro caminho e a pessoa não marcou "Foi
        outra impressão" (`repetir`); depois de gravar, tira o fim da lista aqui no servidor (antes era a tela, que
        ignorava erro). Sem chave (menu da fila): tira da lista o fim mais antigo da peça até a data do registro."""
        chave = str(d.get("chave") or "")
        with self._trava:
            if chave:
                ev = next((e for e in self.kx.eventos() if (e.get("chave") or e.get("quando")) == chave), None)
                if ev is None:
                    raise ErroConflito("esse fim da Kobra X já foi registrado ou tirado da lista em outra tela: "
                                       "nada foi gravado de novo")
                reg = None if d.get("repetir") or ev.get("peca") != d.get("id") else self.ja_registrada(ev)
                if reg:
                    raise ErroConflito(f"a {ev['peca']} já tem registro em {reg.get('Data')} ({_texto_registro(reg)}): "
                                       "nada foi gravado de novo. Se ela foi impressa outra vez, marque \"Foi outra "
                                       "impressão\"; senão, tire esse fim da lista")
            r = self.repo.fila_registrar(
                d["id"], d.get("status"), d.get("tempo"), d.get("consumo"), d.get("nota"), d.get("antes"),
                d.get("motivo_falha", ""), d.get("solucao", ""), bool(d.get("anotar_problema")), d.get("fatiado", ""),
                d.get("data", ""), d.get("juntas") or ())
            try:
                if chave:
                    self.kx.visto(chave)
                else:
                    dia = d["data"] if re.fullmatch(r"20\d{2}-\d{2}-\d{2}", str(d.get("data") or "")) else hoje()
                    saiu = self.kx.esquecer_fim(d["id"], dia)
                    if saiu:
                        log.info("%s registrada pelo menu da fila: o fim %s saiu da lista", d["id"], saiu)
            except Exception:  # noqa: BLE001  (o registro já está gravado; a lista de fins é só um lembrete)
                log.exception("registro de %s gravado, mas o fim não saiu da lista", d.get("id"))
            return r

    def _registrar(self, chave, peca, deu_certo, motivo, nota, consumo, confirmar_peca):
        eventos = self.kx.eventos()
        ev = next((e for e in eventos if chave and (e.get("chave") or e.get("quando")) == chave), None)
        if ev is None:
            if chave:
                raise ErroConflito("esse fim já foi registrado ou tirado da lista em outra tela: nada foi descontado de novo")
            ev = next((e for e in eventos if e.get("resultado") != "não começou"), None)
            if ev is None:
                raise ErroDados("não há impressão terminada para registrar")
        if ev.get("resultado") == "não começou":
            raise ErroDados("a impressora não começou essa impressão: não há o que registrar")
        escolhida = peca or ev.get("peca")
        if not escolhida:
            raise ErroDados("o Selecta não sabe qual peça foi impressa: diga a peça"
                            + (f" (o fatiado é da {', '.join(ev['sugeridas'])}, já registrada)" if ev.get("sugeridas") else ""))
        if ev.get("provavel") and not (peca and confirmar_peca):
            raise ErroDados(f"a peça {ev.get('peca')} é só provável (o nome do arquivo apareceu nas observações): confirme")
        reg = self.ja_registrada(ev) if escolhida == ev.get("peca") else None
        if reg:
            raise ErroConflito(f"a {escolhida} já tem registro em {reg.get('Data')} ({_texto_registro(reg)}): nada foi "
                               "descontado de novo. Se ela foi impressa outra vez, use \"Foi outra impressão\"; senão, "
                               "tire esse fim da lista")
        # M3: a mesma mesa leva as outras peças junto; outra peça escolhida à mão vai sozinha
        pecas = [escolhida]
        if escolhida == ev.get("peca"):
            pecas += [x for x in ev.get("pecas") or [] if x and x != escolhida]
        if consumo is None:
            sem_rolo = [c for c in ev.get("consumo") or [] if not c.get("rolo")]
            if sem_rolo:
                raise ErroDados("não sei o rolo do slot " + ", ".join(str(c["slot"]) for c in sem_rolo)
                                + ": diga no cartão da Kobra X qual rolo está nele, ou registre pela janela")
            consumo = [{"id": c["rolo"], "gramas": c["gramas"]} for c in ev.get("consumo") or []]
        status = "concluído" if deu_certo else "falhou"
        partes = [nota.strip().rstrip(".") + "." if nota and nota.strip() else ""]
        if ev.get("resultado") == "cancelada":
            partes.append(f"Cancelada na Kobra X com {round((ev.get('progresso') or 0) * 100)}%; gramas proporcionais.")
        temps = texto_temperaturas(ev.get("temps"))
        if temps:
            partes.append(temps)
        if ev.get("fonte_tempo") and ev["fonte_tempo"] != "ponte":
            partes.append(f"Tempo pelo {ev['fonte_tempo']}.")
        r = self.repo.fila_registrar(
            escolhida, status, formatar_minutos(ev.get("minutos") or 0) if ev.get("minutos") else "", consumo,
            " ".join(x for x in partes if x), None, motivo_falha=motivo if status == "falhou" else "",
            fatiado=ev.get("arquivo") or "", data=ev.get("data") or "", juntas=pecas[1:])
        self.kx.visto(ev.get("chave") or ev.get("quando"))
        return {**r, "peca": escolhida, "pecas": pecas, "status": status}

