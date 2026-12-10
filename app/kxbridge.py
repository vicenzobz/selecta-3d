"""KX-Bridge: imprimir na Kobra X pela rede de casa (ver PROGRAMAS/REGGAE-SLICER/KX-BRIDGE.md).

O KX-Bridge é um programa à parte (instalado em %LOCALAPPDATA%\\KX-Bridge) que conversa com a impressora
em modo LAN e se apresenta como Moonraker em http://127.0.0.1:7125. Aqui o Selecta 3D:

- liga e desliga a ponte (e, se o usuário quiser, junto com o programa);
- lê o estado (imprimindo/pausada/concluída, porcentagem, camada, temperaturas), a câmera e os slots do ACE;
- manda imprimir um arquivo fatiado: tira o G-code de dentro do .gcode.3mf e envia com print=true;
- pausa, continua e cancela;
- percebe o fim da impressão e guarda um aviso para a tela abrir o registro já preenchido
  (o estoque só baixa quando o usuário confirma o registro).

Endereços conferidos na documentação do KX-Bridge (API.md e código, nov/2026). Uma versão nova da ponte que
mude a interface pede ajuste só neste arquivo (os testes usam uma ponte falsa).
"""
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

from .dados import PASTA_ORGANIZADOR, ErroDados, caminhos_entre_crases

log = logging.getLogger("organizador")

URL_PADRAO = "http://127.0.0.1:7125"
# A06: roteiro do primeiro dia com a Kobra X (o texto de cada passo fica na tela e em PROGRAMAS/REGGAE-SLICER/KX-BRIDGE.md)
# "f0" (princ-v02) é a primeira peça, mandada pelo Anycubic Slicer Next antes de ligar o modo LAN; sai do roteiro
# junto com o cartão quando o primeiro dia for concluído.
PASSOS_PRIMEIRO_DIA = ("f0", "instalar", "online", "status", "slots", "foto", "benchy", "pausar", "fim")
OBJETOS = "print_stats,virtual_sdcard,display_status,extruder,heater_bed"
ATIVOS = ("printing", "paused")
FIM = {"complete": "concluída", "error": "falhou", "standby": "cancelada", "cancelled": "cancelada"}
LIMITE_GCODE = 500 * 1024 * 1024
# F4: foto do fim e timelapse; F7: foto da 1ª camada (placas e peças grandes)
PASTA_FOTOS = "IMPRESSOES/fotos"
PASTA_TIMELAPSE = "IMPRESSOES/timelapse"
QUADRO_MIN_PADRAO = 2  # minutos entre uma foto e outra do timelapse
CAMADA1_MIN = 120  # peça "grande": estimativa acima de 2 h
# princ-v02: o fim só vale depois de a ponte ter mostrado "imprimindo" pelo menos uma vez. Entre o envio e o começo
# (a impressora recebe o arquivo, aquece, nivela) a ponte pode responder "standby", e a 2.x pisca entre os dois.
ESPERA_INICIO = 15 * 60  # segundos de tolerância depois do envio para a impressora começar
LEITURAS_FIM = 3  # leituras seguidas em "standby" para aceitar que parou (complete/error valem na primeira)
FIM_CERTO = ("complete", "error")
# diagnóstico (princ-v02): só leitura; o que parecer credencial ou identificação do aparelho não vai para o arquivo
ARQUIVO_DIAGNOSTICO = f"{PASTA_ORGANIZADOR}/diagnostico-ponte.json"
ARQUIVO_F0 = "PROJETOS/KOBRA-X/teste-f0/f0-teste.stl"  # primeira peça do autor (roteiro do primeiro dia)
ARQUIVO_ROTEIRO = "PROGRAMAS/REGGAE-SLICER/KX-BRIDGE.md"
# princ-v21 (M8): também o histórico e o ACE (mmu), para conferir as durações e o "faltam" da ponte instalada
CONSULTAS_DIAGNOSTICO = ("/server/info", "/printer/info", "/printer/objects/list",
                         "/printer/objects/query?objects=" + OBJETOS, "/kx/filament/slots", "/server/files/list",
                         "/printer/objects/query?objects=mmu,history,toolhead", "/server/history/list?limit=5")
# princ-v21 (revisão de 2026-12-02)
# C2: os fins ficam numa lista (o fim seguinte apagava o anterior). Mexer pelo painel ou calibrar aparece como
# "imprimindo" por segundos e virava impressão: de fora, sem arquivo ou com menos de 2 min sem andar, não conta.
MAX_EVENTOS = 12
TOQUE_CURTO = 120
# C3: "standby" depois da última camada só é concluída se a impressão andou desde que o Selecta a viu e, quando o
# fatiado diz quanto leva, se passou da metade disso (em 27/11 a F09 cancelada virou "concluída" com contadores da F08)
METADE = 0.5
# M7: cada troca de filamento do ACE leva cerca de 1,2 min a mais do que o fatiador conta (F14: 75 trocas, 1h27 a mais)
TROCA_MIN = 1.2
ESTADOS_HISTORICO = {"completed": "concluída", "cancelled": "cancelada", "error": "falhou", "klippy_shutdown": "falhou",
                     "klippy_disconnect": "falhou", "interrupted": "cancelada"}
CHAVE_SENSIVEL = re.compile(r"pass|senha|token|secret|key|user|serial|(^|_)sn$|device|mac|cert|auth|(^|_)ip$|host|addr|cn$",
                            re.IGNORECASE)


def minutos_do_texto(t):
    """'5h12', '5 h 12 min', '43 min', '1:30' → minutos."""
    t = str(t or "").lower().replace(" ", "")
    m = re.fullmatch(r"(\d+):(\d{2})", t)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    h = re.search(r"(\d+(?:[.,]\d+)?)h", t)
    mi = re.search(r"(\d+)(?:min|m(?!s))", t) or re.search(r"h(\d+)$", t)
    total = (float(h.group(1).replace(",", ".")) * 60 if h else 0) + (int(mi.group(1)) if mi else 0)
    return int(total)


def exe_padrao():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "KX-Bridge", "kx-bridge.exe")


def gcode_do_arquivo(caminho):
    """Devolve (nome.gcode, bytes) de um .gcode, ou do G-code de dentro de um .gcode.3mf (Metadata/plate_N.gcode)."""
    nome = os.path.basename(caminho)
    low = nome.lower()
    if low.endswith((".gcode", ".bgcode")):
        with open(caminho, "rb") as f:
            return nome, f.read(LIMITE_GCODE + 1)
    if low.endswith(".3mf"):
        try:
            with zipfile.ZipFile(caminho) as z:
                internos = sorted(n for n in z.namelist() if n.lower().endswith(".gcode"))
                if not internos:
                    raise ErroDados("esse 3MF não está fatiado (não tem G-code dentro): fatie antes")
                dados = z.read(internos[0])
        except zipfile.BadZipFile:
            raise ErroDados("arquivo 3MF inválido")
        base = nome[: -len(".gcode.3mf")] if low.endswith(".gcode.3mf") else nome[:-4]
        return base + ".gcode", dados
    raise ErroDados("para imprimir, use um arquivo fatiado (.gcode ou .gcode.3mf)")


def filamentos_do_arquivo(caminho):
    """Filamentos que o fatiado usa, na ordem do fatiador (Metadata/slice_info.config do .gcode.3mf):
    [{"id": 1, "tipo": "PLA", "cor": "#FFFFFF", "gramas": 10.94}]. Lista vazia se o arquivo não disser."""
    if not str(caminho).lower().endswith(".3mf"):
        return []
    try:
        with zipfile.ZipFile(caminho) as z:
            nome = next((n for n in z.namelist() if n.lower().endswith("slice_info.config")), None)
            if not nome:
                return []
            texto = z.read(nome).decode("utf-8", "replace")
    except (zipfile.BadZipFile, OSError, KeyError):
        return []
    nomes, reais = _nomes_dos_filamentos(caminho)
    saida = []
    for m in re.finditer(r"<filament\b([^>]*)>", texto):
        at = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(1)))
        try:
            n = int(at.get("id") or 0)
        except ValueError:
            continue
        if n < 1:
            continue
        try:
            g = round(float(at.get("used_g") or 0), 2)
        except ValueError:
            g = 0
        cor = (reais.get(n) or at.get("color") or "").strip()[:7]
        cor = cor if cor.startswith("#") else ""
        # princ-v23: fatiado feito fora do Selecta (script da sessão) com as cores postas no projeto também tem a cor do
        # rolo; só a cor padrão do perfil (laranja #F2754E ou branco) não diz nada (F27, 2026-12-03)
        saida.append({"id": n, "tipo": at.get("type") or "", "cor": cor, "gramas": g, "nome": nomes.get(n, ""),
                      "cor_real": n in reais or (bool(cor) and cor.upper() not in CORES_DO_PERFIL)})
    return sorted(saida, key=lambda f: f["id"])


# cores que a linha de comando do fatiador grava quando o projeto não diz a cor (filamento 1 laranja, os outros branco)
CORES_DO_PERFIL = {"#F2754E", "#FFFFFF"}


def _nomes_dos_filamentos(caminho):
    """({N: nome}, {N: cor real}) do filamento N: o que o Selecta gravou ao fatiar (princ-v20) ou, nos fatiados de
    antes, o perfil do estoque usado e a cor dele (default_filament_colour; a "color" do slice_info é a do perfil)."""
    try:
        with zipfile.ZipFile(caminho) as z:
            lista = z.namelist()
            if "Metadata/selecta_filamentos.json" in lista:
                d = json.loads(z.read("Metadata/selecta_filamentos.json").decode("utf-8"))
                fs = [f for f in d.get("filamentos") or [] if f.get("hex")]
                return ({int(f["id"]): str(f.get("nome") or "") for f in fs}, {int(f["id"]): str(f["hex"]) for f in fs})
            if "Metadata/project_settings.config" in lista:
                cfg = json.loads(z.read("Metadata/project_settings.config").decode("utf-8"))
                ids = cfg.get("filament_settings_id") or []
                padrao = cfg.get("default_filament_colour") or []
                # "PLA Print Pulse @Anycubic Kobra X 0.4 nozzle" é o perfil genérico: não diz a cor
                do_estoque = [i for i, n in enumerate(ids) if isinstance(n, str) and n and "@" not in n]
                return ({i + 1: ids[i] for i in do_estoque},
                        {i + 1: padrao[i] for i in do_estoque if i < len(padrao) and re.fullmatch(r"#[0-9A-Fa-f]{6}", str(padrao[i]))})
    except (zipfile.BadZipFile, OSError, KeyError, ValueError, TypeError, AttributeError):
        pass
    return {}, {}


# princ-v20 (2026-11-29, usuário): trocar na hora de imprimir em que slot do ACE sai cada filamento do fatiado, sem
# fatiar de novo. A Kobra X troca de filamento pelas linhas "T0".."T3" do G-code (filamento N = T(N-1) = slot N);
# trocar o número dessas linhas muda o slot. A purga, as temperaturas e o resto do G-code não mudam (é o mesmo
# filamento, só sai de outro slot). Os comentários de cor do cabeçalho seguem a ordem nova dos slots.
RE_TROCA = re.compile(rb"^(T)([0-3])([ \t]*(?:;[^\r\n]*)?\r?)$", re.M)


def validar_mapa(mapa, usados=()):
    """{filamento: slot} (1 a 4) completado para os 4 filamentos sem repetir slot; None se for o normal (N → N)."""
    if not mapa:
        return None
    try:
        m = {int(k): int(v) for k, v in dict(mapa).items()}
    except (TypeError, ValueError):
        raise ErroDados("mapa de slots inválido") from None
    if any(not (1 <= k <= 4 and 1 <= v <= 4) for k, v in m.items()):
        raise ErroDados("mapa de slots inválido: use filamentos e slots de 1 a 4")
    if len(set(m.values())) != len(m):
        raise ErroDados("dois filamentos no mesmo slot: cada filamento precisa de um slot só")
    faltam = [u for u in usados if u not in m]
    if faltam:
        raise ErroDados("o mapa não diz o slot do filamento " + ", ".join(map(str, faltam)))
    livres = [s for s in range(1, 5) if s not in m.values()]
    for f in range(1, 5):
        if f not in m:
            m[f] = f if f in livres else livres[0]
            livres.remove(m[f])
    return None if all(k == v for k, v in m.items()) else m


RE_CAMADA1 = re.compile(rb"^;LAYER_CHANGE\r?$", re.M)


def remapear_gcode(dados, mapa):
    """G-code com o filamento N saindo do slot mapa[N]: troca as linhas Tn e reordena as cores do cabeçalho.
    princ-v24 (2026-12-04, usuário): peça de uma cor fatiada como filamento 1 não tem linha T nenhuma (o fatiador não
    troca para a ferramenta inicial T0) e a impressora usa o slot 1. Para sair de outro slot, entra uma linha Tn antes
    da primeira camada, no mesmo ponto em que o fatiador põe a troca quando a peça é fatiada como filamento N."""
    if not mapa:
        return dados
    if not RE_TROCA.search(dados) and mapa.get(1, 1) != 1:
        m = RE_CAMADA1.search(dados)
        if not m:
            raise ErroDados("não achei a primeira camada no G-code para pôr a troca de slot; fatie a peça como o "
                            "filamento do slot que quer usar")
        fim = b"\r\n" if dados[m.end() - 1:m.end()] == b"\r" else b"\n"
        dados = (dados[:m.start()] + b"; Selecta 3D: peca de uma cor saindo do slot " + str(mapa[1]).encode() + fim
                 + b"T" + str(mapa[1] - 1).encode() + fim + dados[m.start():])
        return dados
    dados = RE_TROCA.sub(lambda m: m.group(1) + str(mapa[int(m.group(2)) + 1] - 1).encode() + m.group(3), dados)

    def cores(m):
        lista = m.group(2).decode("utf-8", "replace").split(";")
        if len(lista) < 4:
            return m.group(0)
        nova = list(lista)
        for f, s in mapa.items():
            if f - 1 < len(lista):
                nova[s - 1] = lista[f - 1]
        return m.group(1) + ";".join(nova).encode("utf-8")
    return re.sub(rb"^(; (?:filament_colour|extruder_colour) = )([^\r\n]*)", cores, dados, flags=re.M)


# ------------------------------------------------------------ princ-v21: peça pelo G-code, gramas e slots
def nome_gcode_de(rel):
    """Nome com que um fatiado chega na impressora (o mesmo de gcode_do_arquivo): "mesa_F23.gcode.3mf" → "mesa_F23.gcode"."""
    nome = os.path.basename(str(rel or "").replace("\\", "/")).strip()
    low = nome.lower()
    if low.endswith(".gcode.3mf"):
        return nome[: -len(".gcode.3mf")] + ".gcode"
    if low.endswith(".3mf"):
        return nome[:-4] + ".gcode"
    if low.endswith((".gcode", ".bgcode")):
        return nome
    return ""


def fatiados_da_linha(r):
    """Caminhos dos fatiados de uma linha da fila (coluna Fatiado). Variantes ficam todas: a F26 tem
    "`…/mesa_F26_ciano-preto.gcode.3mf` ou `…/mesa_F26_ciano-azulescuro.gcode.3mf`"; um caminho que começa com
    ".../" fica na mesma pasta de saídas do primeiro."""
    col = str((r or {}).get("Fatiado") or "")
    caminhos = [c for c in caminhos_entre_crases(col) if re.search(r"\.gcode(\.3mf)?$", c, re.I)]
    if not caminhos:
        t = col.strip().strip("`").strip()
        if re.search(r"\.gcode(\.3mf)?$", t, re.I):
            caminhos = [t]
    saida = []
    for c in caminhos:
        c = c.replace("\\", "/")
        if c.startswith(".../") and saida:
            c = os.path.dirname(os.path.dirname(saida[0])) + "/" + c[4:]
        if c not in saida:
            saida.append(c)
    return saida


FILA_FIM = ("concluído", "falhou")


def pecas_do_gcode(registros, gcode):
    """C1: peças da fila cujo fatiado chega na impressora com o nome `gcode` (print_stats.filename).
    {"pecas": [IDs], "arquivo": caminho do fatiado, "provavel": False} pela coluna Fatiado (mesa junta: todas as linhas
    com o mesmo fatiado); sem nenhuma, a peça cujas Observações citam o arquivo ("provavel": True); senão vazio."""
    alvo = os.path.basename(str(gcode or "").replace("\\", "/")).strip().lower()
    vazio = {"pecas": [], "arquivo": "", "provavel": False}
    if not alvo:
        return vazio
    achadas = []
    for r in registros or ():
        for c in fatiados_da_linha(r):
            if nome_gcode_de(c).lower() == alvo:
                achadas.append((r, c))
                break
    if achadas:
        # a mesma mesa impressa de novo: as linhas ainda abertas vêm antes das já registradas
        abertas = [x for x in achadas if x[0].get("Status") not in FILA_FIM]
        usar = abertas or achadas
        return {"pecas": [r.get("ID") for r, _ in usar], "arquivo": usar[0][1], "provavel": False,
                "ja_registrada": not abertas}
    base = alvo[: -len(".gcode")] if alvo.endswith(".gcode") else alvo
    if len(base) >= 6:
        for r in registros or ():
            if r.get("Status") in FILA_FIM:
                continue
            texto = (str(r.get("Observações") or "") + " " + str(r.get("Arquivo (caminho relativo)") or "")).lower()
            if base in texto:
                return {"pecas": [r.get("ID")], "arquivo": "", "provavel": True}
    return vazio


def info_do_fatiado(caminho):
    """M7 e C3: {"previsao_s": segundos que o fatiador prevê, "trocas": trocas de filamento} de um .gcode.3mf.
    previsao_s None quando o arquivo não diz."""
    saida = {"previsao_s": None, "trocas": 0}
    if not str(caminho or "").lower().endswith(".3mf") or not os.path.isfile(caminho):
        return saida
    try:
        with zipfile.ZipFile(caminho) as z:
            nomes = z.namelist()
            info = next((n for n in nomes if n.lower().endswith("slice_info.config")), None)
            if info:
                texto = z.read(info).decode("utf-8", "replace")
                total = sum(int(float(m.group(1))) for m in re.finditer(r'key="prediction"\s+value="([\d.]+)"', texto))
                saida["previsao_s"] = total or None
            internos = sorted(n for n in nomes if n.lower().endswith(".gcode"))
            if internos:
                saida["trocas"] = trocas_do_gcode(z.read(internos[0]))
    except (zipfile.BadZipFile, OSError, KeyError, ValueError):
        pass
    return saida


def trocas_do_gcode(dados):
    """Quantas vezes o G-code troca de filamento (linhas T0..T3 que mudam o filamento ativo, sem contar a primeira)."""
    atual, trocas = None, 0
    for m in RE_TROCA.finditer(dados or b""):
        t = m.group(2)
        if atual is not None and t != atual:
            trocas += 1
        atual = t
    return trocas


def _sem_acento(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower().strip()) if unicodedata.category(c) != "Mn")


def _rgb(h):
    m = re.fullmatch(r"#?([0-9A-Fa-f]{6})", str(h or "").strip())
    return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if m else None


def _distancia(a, b):
    x, y = _rgb(a), _rgb(b)
    return sum((p - q) ** 2 for p, q in zip(x, y)) if x and y else float("inf")


def rolo_para_filamento(f, rolos, preferidos=()):
    """Rolo do estoque para um filamento do fatiado: a cor escrita no nome do filamento ("PLA Print Pulse laranja
    abóbora", gravado pelo Selecta ao fatiar) ou, sem nome, o rolo de cor mais perto. Entre rolos da mesma cor,
    vence o que já está num slot (preferidos), depois o aberto, depois o lacrado. None se não houver rolo."""
    ativos = [r for r in rolos if str(r.get("Status") or "") != "acabou" and r.get("ID")]
    if not ativos:
        return None
    nome = _sem_acento(f.get("nome"))
    cores = sorted({_sem_acento(r.get("Cor")) for r in ativos if r.get("Cor")}, key=len, reverse=True)
    cor = next((c for c in cores if nome and re.search(r"(^|\W)" + re.escape(c) + r"($|\W)", nome)), None)
    if cor:
        candidatos = [r for r in ativos if _sem_acento(r.get("Cor")) == cor]
    else:
        if not _rgb(f.get("cor")):
            return None
        melhor = min(_distancia(f.get("cor"), r.get("Hex")) for r in ativos)
        if melhor == float("inf"):
            return None
        candidatos = [r for r in ativos if _distancia(f.get("cor"), r.get("Hex")) == melhor]
    ordem = {"na impressora": 0, "aberto": 1, "lacrado": 2}
    candidatos.sort(key=lambda r: (r.get("ID") not in preferidos, ordem.get(str(r.get("Status") or ""), 3), str(r.get("ID"))))
    return candidatos[0]


def mapa_automatico(fios, rolos_slots, rolos, carregados=None):
    """M2: em que slot sai cada filamento usado, pelos rolos que estão nos slots, sem fatiar de novo.
    fios: filamentos_do_arquivo; rolos_slots: {"1": "R08", …}; rolos: linhas da tabela Filamentos do estoque;
    carregados: slots que a impressora diz ter filamento (None = não sei).
    Devolve {"mapa": {filamento: slot} (None = ordem do fatiado), "linhas": [...], "trocas": [{slot, sai, entra}],
    "faltam": [filamentos sem rolo no estoque], "sem_cor": bool}."""
    usados = [f for f in fios or () if (f.get("gramas") or 0) > 0]
    por_id = {r.get("ID"): r for r in rolos or ()}
    no_slot = {int(k): v for k, v in (rolos_slots or {}).items() if str(k).isdigit() and v}
    sem_cor = any(f.get("cor_real") is False for f in usados) and len(usados) > 1
    linhas, trocas, faltam = [], [], []
    ocupados = {}
    desejo = {}
    for f in usados:
        desejo[f["id"]] = rolo_para_filamento(f, rolos or (), preferidos=set(no_slot.values()))
    if sem_cor:
        # fatiado de antes da princ-v20: a cor guardada é a do perfil; vale a ordem do fatiado (filamento N, slot N)
        for f in usados:
            ocupados[f["id"]] = f["id"]
    else:
        # 1) o rolo certo já está num slot
        for f in usados:
            r = desejo[f["id"]]
            if not r:
                continue
            s = next((n for n, rid in no_slot.items() if rid == r.get("ID") and n not in ocupados.values()), None)
            if s is None:  # outro rolo da mesma cor no slot também serve
                s = next((n for n, rid in no_slot.items() if n not in ocupados.values() and rid in por_id
                          and _sem_acento(por_id[rid].get("Cor")) == _sem_acento(r.get("Cor"))), None)
            if s is not None:
                ocupados[f["id"]] = s
        # 2) os outros entram num slot livre: vazio primeiro, depois um que esta impressão não usa (o do mesmo número antes)
        for f in usados:
            if f["id"] in ocupados:
                continue
            livres = [n for n in range(1, 5) if n not in ocupados.values()]
            if not livres:
                break
            vazios = [n for n in livres if n not in no_slot or (carregados is not None and n not in carregados)]
            escolha = (f["id"] if f["id"] in vazios else (vazios[0] if vazios else (f["id"] if f["id"] in livres else livres[0])))
            ocupados[f["id"]] = escolha
            r = desejo[f["id"]]
            if r:
                trocas.append({"slot": escolha, "sai": no_slot.get(escolha) or "", "entra": r.get("ID"),
                               "filamento": f["id"]})
    for f in usados:
        r = desejo[f["id"]]
        s = ocupados.get(f["id"], f["id"])
        if not r:
            faltam.append(f["id"])
        no = no_slot.get(s)
        linhas.append({"filamento": f["id"], "slot": s, "gramas": f.get("gramas") or 0, "cor_fatiado": f.get("cor") or "",
                       "nome": f.get("nome") or "", "rolo": (r or {}).get("ID") or "", "cor": (r or {}).get("Cor") or "",
                       "hex": (r or {}).get("Hex") or f.get("cor") or "", "no_slot": no or "",
                       "ok": bool(no and r and (no == r.get("ID") or (no in por_id and _sem_acento(por_id[no].get("Cor"))
                                                                     == _sem_acento(r.get("Cor")))))})
    mapa = {f: s for f, s in ocupados.items()}
    if sem_cor or all(f == s for f, s in mapa.items()):
        mapa_final = None
    else:
        try:
            mapa_final = validar_mapa(mapa, list(mapa))
        except ErroDados:
            mapa_final = None
    return {"mapa": mapa_final, "linhas": linhas, "trocas": trocas, "faltam": faltam, "sem_cor": sem_cor}


def consumo_do_fatiado(fios, mapa=None, rolos_slots=None, fator=1.0):
    """C4: gramas de cada rolo pelo slice_info do próprio fatiado. O filamento N sai do slot mapa[N] (ou N), e o rolo
    é o que está nesse slot. fator < 1 para impressão que parou no meio (progresso). [{rolo, gramas, slot, filamento}]"""
    m = {int(k): int(v) for k, v in (mapa or {}).items()}
    rs = {str(k): v for k, v in (rolos_slots or {}).items() if v}
    saida = []
    for f in fios or ():
        g = round((f.get("gramas") or 0) * max(0.0, min(1.0, fator)), 2)
        if g <= 0:
            continue
        slot = m.get(f["id"], f["id"])
        saida.append({"filamento": f["id"], "slot": slot, "rolo": rs.get(str(slot), ""), "gramas": g,
                      "cor": f.get("cor") or ""})
    return saida


def _num(v):
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def _sem_segredos(v):
    if isinstance(v, dict):
        return {k: ("(oculto)" if CHAVE_SENSIVEL.search(str(k)) else _sem_segredos(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [_sem_segredos(x) for x in v[:200]]
    if isinstance(v, str):
        return re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "(ip)", v)[:2000]
    return v


class KXBridge:
    def __init__(self, repo, config=None, url=None, exe=None, intervalo=5.0):
        self.repo = repo
        self.config = config
        self.url = (url or (config["ponte_url"] if config is not None else None) or URL_PADRAO).rstrip("/")
        self.exe = exe or exe_padrao()
        self.intervalo = intervalo
        self._processo = None
        self._trava = threading.Lock()
        self._ultimo = {}
        self.avisos = None  # app.avisos.Avisos (A11), ligado pelo selecta3d.pyw
        self.deteccao = None  # app.deteccao.Deteccao (A12), ligado pelo selecta3d.pyw
        self._estado_ant = None
        self._pausa_pedida = None  # princ-v12 (D2): hora em que a ponte aceitou um Pausar
        self._estados_na_pausa = []
        self._fins = 0  # leituras seguidas em estado de fim
        self._cancelar_pedido = False  # o usuário cancelou por aqui: o "standby" seguinte é fim de verdade
        self._parar = threading.Event()
        self._thread = None

    def _cfg(self, k):
        try:
            return self.config[k] if self.config is not None else None
        except KeyError:
            return None

    # ------------------------------------------------------------ C2: fins pendentes (lista)
    def eventos(self):
        """Fins ainda não registrados nem dispensados, do mais antigo para o mais novo."""
        lista = self._cfg("impressao_eventos")
        if lista is None:  # config.json de antes da princ-v21: um fim só
            ev = self._cfg("impressao_evento")
            lista = [ev] if ev else []
        return [e for e in lista if isinstance(e, dict)]

    def _guardar_eventos(self, lista):
        if self.config is None:
            return
        lista = list(lista)[-MAX_EVENTOS:]
        self.config["impressao_eventos"] = lista
        self.config["impressao_evento"] = lista[0] if lista else None

    def _novo_evento(self, evento):
        self._guardar_eventos(self.eventos() + [evento])

    def _fila(self):
        repo = getattr(self, "repo", None)
        if repo is None:
            return []
        try:
            return repo._doc("fila-impressao.md").tabela("Fila").registros()
        except Exception:  # noqa: BLE001  (sem fila: segue sem saber a peça)
            return []

    # ------------------------------------------------------------ conversa com a ponte
    def _req(self, caminho, metodo="GET", dados=None, cab=None, prazo=6, binario=False):
        req = urllib.request.Request(self.url + caminho, data=dados, method=metodo, headers=cab or {})
        try:
            with urllib.request.urlopen(req, timeout=prazo) as r:
                corpo = r.read(LIMITE_GCODE)
        except urllib.error.HTTPError as e:
            texto = ""
            try:
                texto = json.loads(e.read().decode("utf-8", "replace")).get("error", "")
            except Exception:  # noqa: BLE001
                pass
            if isinstance(texto, dict):
                texto = texto.get("message", "")
            raise ErroDados(f"a ponte respondeu com erro {e.code}" + (f": {texto}" if texto else ""))
        except (urllib.error.URLError, OSError) as e:
            raise ErroDados(f"a ponte KX-Bridge não respondeu ({getattr(e, 'reason', '') or e})")
        if binario:
            return corpo
        try:
            j = json.loads(corpo.decode("utf-8") or "{}")
        except ValueError:
            raise ErroDados("resposta estranha da ponte")
        return j.get("result", j) if isinstance(j, dict) else j

    def online(self):
        try:
            self._req("/server/info", prazo=2)
            return True
        except ErroDados:
            return False

    # ------------------------------------------------------------ ligar e desligar o programa da ponte
    def instalada(self):
        return os.path.isfile(self.exe)

    def ligar(self, esperar=12):
        if self.online():
            return self.estado()
        if not self.instalada():
            raise ErroDados("KX-Bridge não instalado (rode PROGRAMAS\\REGGAE-SLICER\\scripts\\instalar-kx-bridge.bat)")
        # princ-v15 (2026-11-27): a ponte abre o ffmpeg da câmera, que é um programa de console. Com a ponte num
        # console oculto (novo console + SW_HIDE), o ffmpeg herda esse console e também não aparece.
        extra = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
            extra = {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": si}
        with self._trava:
            self._processo = subprocess.Popen([self.exe], cwd=os.path.dirname(self.exe),
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **extra)
        fim = time.time() + esperar
        while time.time() < fim:
            if self.online():
                break
            time.sleep(0.5)
        log.info("KX-Bridge ligado pelo Selecta 3D")
        return self.estado()

    def desligar(self):
        """Fecha só a ponte que o Selecta 3D abriu (uma aberta à mão continua)."""
        with self._trava:
            p, self._processo = self._processo, None
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
            log.info("KX-Bridge desligado pelo Selecta 3D")
        return self.estado()

    def definir_auto(self, ligado):
        if self.config is None:
            raise ErroDados("sem configuração")
        self.config["ponte_auto"] = bool(ligado)
        return self.estado()

    # ------------------------------------------------------------ estado
    def _status(self):
        r = self._req("/printer/objects/query?objects=" + OBJETOS)
        st = (r.get("status") if isinstance(r, dict) else None) or {}
        ps, vs = st.get("print_stats") or {}, st.get("virtual_sdcard") or {}
        ds, ex, mesa = st.get("display_status") or {}, st.get("extruder") or {}, st.get("heater_bed") or {}
        info = ps.get("info") or {}
        prog = vs.get("progress")
        if prog is None:
            prog = ds.get("progress")
        return {
            "estado": ps.get("state") or "standby",
            "arquivo": ps.get("filename") or "",
            "progresso": round(float(prog or 0), 4),
            "camada": info.get("current_layer"),
            "camadas": info.get("total_layer"),
            "bico": ex.get("temperature"), "bico_alvo": ex.get("target"),
            "mesa": mesa.get("temperature"), "mesa_alvo": mesa.get("target"),
            # C5: durações da própria ponte (segundos, como no Moonraker); 0 quando ela não diz
            "duracao_s": _num(ps.get("print_duration")), "total_s": _num(ps.get("total_duration")),
            "restante_s": _num(ps.get("remain_time")),
        }

    def _slots(self):
        try:
            r = self._req("/kx/filament/slots")
        except ErroDados:
            return []
        lista = r if isinstance(r, list) else (r.get("slots") if isinstance(r, dict) else None) or []
        saida = []
        for s in lista:
            if not isinstance(s, dict):
                continue
            cor = str(s.get("color_hex") or "").strip()
            if cor and not cor.startswith("#"):
                cor = "#" + cor
            saida.append({"slot": s.get("slot_index"), "material": s.get("material") or "", "cor": cor[:7],
                          "carregado": s.get("status") == "loaded", "nome": s.get("filament_name") or ""})
        return saida

    def _versao(self):
        try:
            r = self._req("/printer/info", prazo=2)
            return str(r.get("software_version") or "") if isinstance(r, dict) else ""
        except ErroDados:
            return ""

    def estado(self):
        cfg = self.config
        base = {
            "instalada": self.instalada(), "url": self.url, "online": False,
            "auto": bool(cfg["ponte_auto"]) if cfg is not None else False,
            "ligada_por_nos": self._processo is not None and self._processo.poll() is None,
            "atual": self._cfg("impressao_atual") or None,
            "eventos": self.eventos(),
            "primeiro_dia": self.primeiro_dia(),
            "rolos_slots": self.rolos_slots(),
            "deteccao": self.deteccao.estado() if self.deteccao is not None else None,
            "camada1": self._cfg("impressao_camada1") or None,
            "timelapse": self.timelapse_cfg(),
        }
        base["evento"] = base["eventos"][0] if base["eventos"] else None
        try:
            st = self._status()
        except ErroDados as e:
            base["erro"] = str(e)
            return base
        base.update({"online": True, "impressora": st, "slots": self._slots(), "versao": self._versao()})
        if getattr(self, "_pausa_pedida", None):
            if st["estado"] not in ATIVOS:
                self._pausa_pedida = None  # acabou ou foi cancelada
            else:
                base["pausa_pedida"] = True
                if st["estado"] not in self._estados_na_pausa:
                    self._estados_na_pausa.append(st["estado"])
                    log.info("pausa pela ponte: a ponte diz %r", st["estado"])
        if base["atual"] and not base["atual"].get("visto") and st["estado"] not in ATIVOS:
            base["aguardando_inicio"] = True
            base["aguardando_min"] = round((time.time() - (base["atual"].get("enviado") or time.time())) / 60)
            # princ-v12 (D4): 3 min depois do envio sem nenhum aquecimento pedido = a impressora não aceitou o arquivo
            parado = not (st.get("bico_alvo") or 0) and not (st.get("mesa_alvo") or 0)
            base["sem_aquecer"] = parado and time.time() - (base["atual"].get("enviado") or time.time()) >= 180
        if base["atual"] and base["atual"].get("inicio") and base["atual"].get("visto"):
            decorrido = time.time() - base["atual"]["inicio"]
            # C5: o tempo da ponte vale mais que o relógio do Selecta (que conta só desde que viu a impressão)
            da_ponte = st.get("total_s") or st.get("duracao_s") or 0
            if da_ponte > 60:
                decorrido = da_ponte
            base["decorrido_min"] = round(decorrido / 60)
            if st["estado"] in ATIVOS and st["progresso"] > 0.02:
                pelo_progresso = decorrido * (1 - st["progresso"]) / st["progresso"]
                resta = st.get("restante_s") or 0
                # remain_time da ponte, se for coerente com o progresso (a unidade não é documentada)
                usar = resta if resta and 1 / 8 < resta / max(pelo_progresso, 1) < 8 else pelo_progresso
                base["restante_min"] = round(usar / 60)
        with self._trava:
            self._ultimo = base
        return base

    # ------------------------------------------------------------ imprimir e controlar
    def imprimir(self, rel, peca=None, mapa=None):
        caminho = self.repo.caminho_seguro(rel)
        if not os.path.isfile(caminho):
            raise ErroDados("arquivo não encontrado")
        st = self._status()
        if st["estado"] in ATIVOS:
            raise ErroDados("a impressora já está imprimindo")
        pendente = (self.config["impressao_atual"] if self.config is not None else None) or None
        if pendente and not pendente.get("visto") and time.time() - (pendente.get("enviado") or 0) < ESPERA_INICIO:
            raise ErroDados("já mandei um arquivo e a impressora ainda não começou; espere ou cancele na impressora")
        # princ-v12 (2026-11-26, D4): a ponte aceita um fatiado que usa um slot vazio e a impressora fica parada,
        # sem aviso. O filamento N sai do slot N: se algum filamento usado cair num slot vazio, não manda.
        usados = [f for f in filamentos_do_arquivo(caminho) if f["gramas"] > 0]
        mapa = validar_mapa(mapa, [f["id"] for f in usados] if mapa else ())
        slot_de = (lambda n: mapa[n]) if mapa else (lambda n: n)
        slots = self._slots()
        if slots:
            vazios = [f for f in usados
                      if not any(s.get("slot") == slot_de(f["id"]) - 1 and s.get("carregado") for s in slots)]
            if vazios:
                raise ErroDados("não mandei: o fatiado usa " + ", ".join(
                    f"o filamento {f['id']} ({f['gramas']:g} g) no slot {slot_de(f['id'])}" for f in vazios)
                    + (", que está vazio" if len(vazios) == 1 else ", que estão vazios")
                    + ". Carregue o slot, escolha outro slot na janela ou fatie de novo só com os slots carregados.")
        nome, dados = gcode_do_arquivo(caminho)
        if len(dados) > LIMITE_GCODE:
            raise ErroDados("G-code grande demais")
        if mapa:
            dados = remapear_gcode(dados, mapa)
        borda = "----org3d" + uuid.uuid4().hex
        partes = [
            f'--{borda}\r\nContent-Disposition: form-data; name="print"\r\n\r\ntrue\r\n'.encode(),
            (f'--{borda}\r\nContent-Disposition: form-data; name="file"; filename="{nome}"\r\n'
             "Content-Type: application/octet-stream\r\n\r\n").encode("utf-8"),
            dados, f"\r\n--{borda}--\r\n".encode(),
        ]
        r = self._req("/server/files/upload", "POST", b"".join(partes),
                      {"Content-Type": f"multipart/form-data; boundary={borda}"}, prazo=180)
        if isinstance(r, dict) and r.get("filament_mismatch"):
            det = r.get("mismatch_details")
            raise ErroDados("a ponte não começou: os filamentos dos slots não batem com o arquivo"
                            + (f" ({json.dumps(det, ensure_ascii=False)[:200]})" if det else ""))
        agora = time.time()
        # M3: as outras peças da fila com o mesmo fatiado saem na mesma mesa. princ-v28 (revisão de 2026-12-09): pelo
        # arquivo, não pelo nome do G-code (a F64 usa uma cópia do fatiado da F33, com o mesmo nome), e uma peça só
        # "provável" (o nome do arquivo citado nas Observações) nunca entra junto
        fila = self._fila()
        mesmas = [r.get("ID") for r in fila if r.get("ID") and r.get("Status") not in FILA_FIM
                  and any(self._mesmo_arquivo(c, caminho) for c in fatiados_da_linha(r))]
        if not peca:
            achadas = pecas_do_gcode(fila, nome)
            if mesmas:
                peca = mesmas[0]
            elif achadas["pecas"] and not achadas["provavel"] and not achadas.get("ja_registrada"):
                peca = achadas["pecas"][0]
        pecas = ([peca] if peca else []) + [p for p in mesmas if p != peca]
        info = info_do_fatiado(caminho)
        atual = {"peca": peca or "", "pecas": pecas, "arquivo": rel, "gcode": nome, "inicio": agora, "enviado": agora,
                 "visto": False, "chave": self._chave(peca), "mapa": {str(k): v for k, v in mapa.items()} if mapa else None,
                 "previsao_s": info["previsao_s"], "trocas": info["trocas"], "por": "selecta"}
        if self.config is not None:
            self.config["impressao_atual"] = atual
            self.config["impressao_camada1"] = None
            # um "não começou" da mesma peça perde o sentido quando ela é mandada de novo (os outros fins ficam)
            self._guardar_eventos([e for e in self.eventos()
                                   if not (e.get("resultado") == "não começou" and e.get("peca") in pecas)])
        self._fins = 0
        self._cancelar_pedido = False
        for p in pecas:
            try:
                self.repo.fila_atualizar(p, {"Status": "imprimindo"}, None, autor="programa", origem="KX-Bridge")
            except Exception:  # noqa: BLE001  (a impressão já foi; o status a tela ajusta)
                log.exception("não consegui marcar %s como imprimindo", p)
        return {"ok": True, "gcode": nome, "peca": peca or "", "pecas": pecas, "mapa": atual["mapa"]}

    def _comando(self, acao):
        self._req(f"/printer/print/{acao}", "POST", b"")
        return self.estado()

    def pausar(self):
        # princ-v12 (D2): a v0.9.29 pausa a impressora mas continua dizendo "printing"; guarda que a pausa foi
        # aceita para a tela mostrar Continuar mesmo assim
        self._req("/printer/print/pause", "POST", b"")
        self._pausa_pedida = time.time()
        self._estados_na_pausa = []
        return self.estado()

    def continuar(self):
        self._req("/printer/print/resume", "POST", b"")
        if getattr(self, "_pausa_pedida", None):
            log.info("pausa pela ponte: estados vistos enquanto pausada: %s", ", ".join(self._estados_na_pausa) or "nenhum")
        self._pausa_pedida = None
        return self.estado()

    def cancelar(self):
        # marca só depois de a ponte aceitar: se o pedido falhar, um "standby" passageiro não encerra a impressão
        self._req("/printer/print/cancel", "POST", b"")
        self._cancelar_pedido = True
        self._pausa_pedida = None
        return self.estado()

    def foto(self):
        return self._req("/api/camera/snapshot", binario=True, prazo=4)

    def filamentos(self, rel):
        """Filamentos do fatiado, para a tela mostrar "filamento N → slot N" antes de enviar."""
        caminho = self.repo.caminho_seguro(rel)
        if not os.path.isfile(caminho):
            raise ErroDados("arquivo não encontrado")
        # "remapear": a tela só oferece trocar os slots quando o programa já sabe trocar (princ-v20)
        # "uma_cor": princ-v24, sabe pôr a troca no G-code de peça de uma cor sem linha T
        return {"filamentos": filamentos_do_arquivo(caminho), "remapear": True, "uma_cor": True}

    def diagnostico(self):
        """Guarda as respostas de leitura da ponte num arquivo, para conferir a interface da versão instalada.
        Não manda comando nenhum para a impressora."""
        saida = {"quando": time.strftime("%Y-%m-%d %H:%M"), "url": "(endereço local da ponte)", "consultas": {}}
        for c in CONSULTAS_DIAGNOSTICO:
            try:
                saida["consultas"][c] = _sem_segredos(self._req(c, prazo=4))
            except ErroDados as e:
                saida["consultas"][c] = {"erro": str(e)}
        respondeu = sum(1 for v in saida["consultas"].values() if not (isinstance(v, dict) and set(v) == {"erro"}))
        destino = self.repo.caminho(ARQUIVO_DIAGNOSTICO)
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        with open(destino, "w", encoding="utf-8", newline="\n") as f:
            json.dump(saida, f, ensure_ascii=False, indent=2)
        return {"ok": True, "arquivo": ARQUIVO_DIAGNOSTICO, "respondeu": respondeu, "total": len(CONSULTAS_DIAGNOSTICO)}

    # ------------------------------------------------------------ roteiro do primeiro dia (A06)
    def primeiro_dia(self):
        """{"passos": {id: "ok"|"falhou"}, "concluido": bool, "quando": {id: "AAAA-MM-DD HH:MM"}} guardado em config.json."""
        d = (self.config["primeiro_dia"] if self.config is not None else None) or {}
        # pasta do autor (com o teste F0 e o KX-BRIDGE.md): roteiro do primeiro dia; outras pastas: roteiro geral
        return {"passos": dict(d.get("passos") or {}), "concluido": bool(d.get("concluido")),
                "quando": dict(d.get("quando") or {}),
                "tem_f0": os.path.isfile(self.repo.caminho(ARQUIVO_F0)),
                "tem_roteiro": os.path.isfile(self.repo.caminho(ARQUIVO_ROTEIRO))}

    def marcar_primeiro_dia(self, passo, valor):
        if self.config is None:
            raise ErroDados("sem configuração")
        d = self.primeiro_dia()
        if passo == "concluido":
            d["concluido"] = bool(valor)
        else:
            if passo not in PASSOS_PRIMEIRO_DIA:
                raise ErroDados(f"passo desconhecido: {passo}")
            if valor in ("ok", "falhou"):
                d["passos"][passo] = valor
                d["quando"][passo] = time.strftime("%Y-%m-%d %H:%M")
            elif not valor:
                d["passos"].pop(passo, None)
                d["quando"].pop(passo, None)
            else:
                raise ErroDados("valor deve ser ok, falhou ou vazio")
        self.config["primeiro_dia"] = d
        return self.estado()

    # ------------------------------------------------------------ rolo do estoque em cada slot (A08)
    def rolos_slots(self):
        """{"1": "R07", …}: rolo do estoque em cada slot do ACE. princ-v21 (C7): vale a coluna Local do estoque
        ("Kobra X, slot 1"), a mesma que as sessões e quem imprime atualizam; o config.json fica de reserva."""
        repo = getattr(self, "repo", None)
        do_estoque = repo.rolos_nos_slots() if repo is not None and hasattr(repo, "rolos_nos_slots") else {}
        if do_estoque:
            return do_estoque
        d = self._cfg("rolos_slots") or {}
        return {str(k): v for k, v in d.items() if v}

    def ligar_rolo(self, slot, rolo):
        if self.config is None:
            raise ErroDados("sem configuração")
        try:
            n = int(slot)
        except (TypeError, ValueError):
            raise ErroDados("slot inválido") from None
        if not 1 <= n <= 8:
            raise ErroDados("slot inválido")
        rolo = str(rolo or "").strip().upper()
        if rolo and not (rolo.startswith("R") and rolo[1:].isdigit()):
            raise ErroDados("rolo inválido (use o ID do estoque, ex.: R07)")
        # C7: grava primeiro no estoque (Local e Status), que é o que vale; sem estoque.md fica só no config.json
        if os.path.isfile(self.repo.caminho("estoque.md")):
            self.repo.estoque_slot(n, rolo)
        d = self.rolos_slots()
        if rolo:
            for k in [k for k, v in d.items() if v == rolo]:
                d.pop(k)  # um rolo só fica num slot
            d[str(n)] = rolo
        else:
            d.pop(str(n), None)
        self.config["rolos_slots"] = d
        return self.estado()

    def visto(self, chave=None):
        """Tira um fim da lista (o da chave; sem chave, o mais antigo)."""
        lista = self.eventos()
        if chave:
            resto = [e for e in lista if (e.get("chave") or e.get("quando")) != chave]
        else:
            resto = lista[1:]
        self._guardar_eventos(resto)
        return {"ok": True, "eventos": resto}

    def esquecer_fim(self, peca, dia):
        """princ-v28: a peça `peca` acabou de ser registrada à mão (menu da fila), com a data `dia`. Tira da lista o fim
        mais antigo dela que terminou até esse dia: antes ele ficava, travava a próxima impressão e era registrado de
        novo (F24 três vezes em 03/12, F64 de novo em 07/12). Um só: se ela foi impressa duas vezes, o outro fim fica
        para o segundo registro. Devolve a chave do fim que saiu, ou ""."""
        lista = self.eventos()
        for e in lista:
            if (peca and e.get("resultado") != "não começou" and str(e.get("data") or "") <= dia
                    and (e.get("peca") == peca or peca in (e.get("pecas") or []))):
                chave = e.get("chave") or e.get("quando")
                self._guardar_eventos([x for x in lista if x is not e])
                return chave or ""
        return ""

    def _mesmo_arquivo(self, rel, caminho):
        """O caminho relativo `rel` (coluna Fatiado) é o arquivo `caminho`?"""
        try:
            outro = self.repo.caminho_seguro(rel)
        except ErroDados:
            return False
        return os.path.normcase(os.path.realpath(outro)) == os.path.normcase(os.path.realpath(caminho))

    def camada1_visto(self):
        if self.config is not None:
            self.config["impressao_camada1"] = None
        return {"ok": True}

    # ------------------------------------------------------------ F4 e F7: fotos e timelapse
    @staticmethod
    def _chave(peca):
        return time.strftime("%Y-%m-%d_%H%M") + "_" + (re.sub(r"[^A-Za-z0-9]+", "", peca or "") or "sem-peca")

    def timelapse_cfg(self):
        d = (self.config["timelapse"] if self.config is not None else None) or {}
        return {"ligado": d.get("ligado", True), "minutos": max(1, int(d.get("minutos") or QUADRO_MIN_PADRAO))}

    def configurar_timelapse(self, ligado=None, minutos=None):
        if self.config is None:
            raise ErroDados("sem configuração")
        d = self.timelapse_cfg()
        if ligado is not None:
            d["ligado"] = bool(ligado)
        if minutos is not None:
            try:
                d["minutos"] = max(1, min(30, int(minutos)))
            except (TypeError, ValueError):
                raise ErroDados("minutos inválidos") from None
        self.config["timelapse"] = d
        return self.estado()

    def _guardar_foto(self, rel_pasta, nome):
        """Tira uma foto da câmera e guarda em rel_pasta/nome; devolve o caminho relativo (ou "")."""
        try:
            dados = self.foto()
        except ErroDados:
            return ""
        if not dados or len(dados) < 200:
            return ""
        pasta = self.repo.caminho(rel_pasta)
        os.makedirs(pasta, exist_ok=True)
        with open(os.path.join(pasta, nome), "wb") as f:
            f.write(dados)
        return f"{rel_pasta}/{nome}"

    def _peca_pede_camada1(self, peca, provavel=False):
        """F7: placas e peças grandes (estimativa > 2 h) pedem atenção na 1ª camada. princ-v21 (O2): a foto sai
        sempre; isto decide só se avisa (peça desconhecida também avisa)."""
        if not peca or provavel:
            return True
        try:
            fila = {r.get("ID"): r for r in self._fila()}
            r = fila.get(peca) or {}
            if "PLACAS" in str(r.get("Arquivo (caminho relativo)") or "").upper():
                return True
            for e in self.repo._doc("impressoes.md").tabela("Estimativas").registros():
                if e.get("Peça") == peca:
                    return minutos_do_texto(e.get("Tempo")) > CAMADA1_MIN
        except Exception:  # noqa: BLE001
            log.exception("não consegui ver se %s pede a foto da 1ª camada", peca)
        return False

    @staticmethod
    def _temperaturas(st):
        return {"bico": st.get("bico"), "bico_alvo": st.get("bico_alvo"), "mesa": st.get("mesa"), "mesa_alvo": st.get("mesa_alvo")}

    def _durante(self, st, atual):
        """A cada rodada com a impressora imprimindo: temperaturas da 1ª camada (M6), foto da 1ª camada (F7, O2)
        e quadros do timelapse (F4)."""
        cfg = self.config
        if cfg is None:
            return
        mudou = False
        if not atual.get("chave"):
            atual["chave"] = self._chave(atual.get("peca"))
            mudou = True
        camada = st.get("camada") or 0
        # M6: na F07 manchada de 28/11 não deu para saber se a mesa estava fria. Guarda o alvo e a leitura da 1ª camada.
        # princ-v28 (revisão de 2026-12-09): a leitura guardada era a primeira, ainda no pré-aquecimento (os registros
        # até 09/12 dizem "mesa 65 °C (lida 31 °C), bico 250 °C": mesa fria e o bico na limpeza do G9111). Agora vale a
        # primeira leitura com a camada 1 andando; sem ela, a última do pré-aquecimento.
        velho = atual.get("temps_c1") or {}
        if (camada <= 1 and not atual.get("camada1_feita") and velho.get("camada") != 1
                and (st.get("mesa_alvo") or st.get("bico_alvo"))):
            novo = self._temperaturas(st)
            if camada == 1:
                atual["temps_c1"] = {**novo, "camada": 1}
                mudou = True
            elif (not velho or abs((novo.get("mesa") or 0) - (velho.get("mesa") or 0)) >= 2
                  or novo.get("mesa_alvo") != velho.get("mesa_alvo") or novo.get("bico_alvo") != velho.get("bico_alvo")):
                atual["temps_c1"] = novo
                mudou = True
        if not atual.get("camada1_feita") and camada >= 2:
            atual["camada1_feita"] = True
            atual["temps_depois"] = self._temperaturas(st)
            mudou = True
            foto = self._guardar_foto(PASTA_FOTOS, atual["chave"] + "_camada1.jpg")
            avisar = self._peca_pede_camada1(atual.get("peca"), atual.get("provavel"))
            ev = {"peca": atual.get("peca", ""), "foto": foto, "quando": time.strftime("%Y-%m-%d %H:%M"), "avisar": avisar}
            if foto or avisar:
                cfg["impressao_camada1"] = ev
            if avisar and self.avisos is not None:
                self.avisos.avisar("primeira_camada", f"{ev['peca'] or atual.get('gcode') or 'Impressão'}: 1ª camada pronta. "
                                                      "Confira a foto no Selecta 3D e pause se não estiver grudando bem.")
        tl = self.timelapse_cfg()
        if tl["ligado"] and time.time() - (atual.get("ultimo_quadro") or 0) >= tl["minutos"] * 60:
            n = int(atual.get("quadros") or 0) + 1
            if self._guardar_foto(f"{PASTA_TIMELAPSE}/{atual['chave']}", f"{n:04d}.jpg"):
                atual["quadros"] = n
            atual["ultimo_quadro"] = time.time()
            mudou = True
        if mudou:
            cfg["impressao_atual"] = atual

    def _montar_video(self, chave):
        """Junta os quadros num MP4 se o ffmpeg existir no PC (senão a tela passa as fotos em sequência)."""
        ffmpeg = shutil.which("ffmpeg") or next((p for p in (self.repo.caminho("PROGRAMAS/SELECTA-3D/ferramentas/ffmpeg.exe"),)
                                                  if os.path.isfile(p)), None)
        pasta = self.repo.caminho(f"{PASTA_TIMELAPSE}/{chave}")
        if not ffmpeg or not os.path.isdir(pasta) or len([n for n in os.listdir(pasta) if n.endswith(".jpg")]) < 5:
            return
        try:
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-framerate", "12", "-i", os.path.join(pasta, "%04d.jpg"),
                            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", os.path.join(pasta, "timelapse.mp4")],
                           timeout=600, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            log.exception("não consegui montar o timelapse")

    def midia(self):
        """Fotos e timelapses guardados, por chave (AAAA-MM-DD_HHMM_Fnn), para a tela de Impressões."""
        saida = {}
        pf = self.repo.caminho(PASTA_FOTOS)
        if os.path.isdir(pf):
            for n in sorted(os.listdir(pf)):
                m = re.fullmatch(r"(.+)_(fim|camada1)\.jpg", n)
                if m:
                    saida.setdefault(m.group(1), {})[m.group(2)] = f"{PASTA_FOTOS}/{n}"
        pt = self.repo.caminho(PASTA_TIMELAPSE)
        if os.path.isdir(pt):
            for d in sorted(os.listdir(pt)):
                p = os.path.join(pt, d)
                if not os.path.isdir(p):
                    continue
                quadros = sorted(n for n in os.listdir(p) if re.fullmatch(r"\d{4}\.jpg", n))
                item = saida.setdefault(d, {})
                item["quadros"] = [f"{PASTA_TIMELAPSE}/{d}/{n}" for n in quadros]
                if os.path.isfile(os.path.join(p, "timelapse.mp4")):
                    item["video"] = f"{PASTA_TIMELAPSE}/{d}/timelapse.mp4"
        for k, v in saida.items():
            m = re.match(r"(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})_(.*)", k)
            if m:
                v.update(data=m.group(1), hora=f"{m.group(2)}:{m.group(3)}", peca="" if m.group(4) == "sem-peca" else m.group(4))
        return saida

    # ------------------------------------------------------------ acompanhar e perceber o fim
    def _arquivo_local(self, atual):
        """Caminho no PC do fatiado desta impressão (para gramas e previsão), ou ""."""
        rel = (atual or {}).get("arquivo") or ""
        repo = getattr(self, "repo", None)
        if not rel or repo is None:
            return ""
        try:
            p = repo.caminho_seguro(rel)
        except ErroDados:
            return ""
        return p if os.path.isfile(p) else ""

    @staticmethod
    def _marcar_inicio(atual, st):
        """C3: de onde a impressão partiu quando o Selecta a viu (contadores velhos da impressão anterior não contam)."""
        atual["prog_ini"] = st.get("progresso") or 0
        atual["camada_ini"] = st.get("camada") or 0

    def _comecou_fora(self, st):
        """Impressão que começou por outro caminho (páginas de passo a passo, sessões, painel da impressora). C1: a peça vem
        do nome do G-code comparado com a coluna Fatiado, não da primeira linha "imprimindo"."""
        achadas = pecas_do_gcode(self._fila(), st.get("arquivo"))
        ja = bool(achadas.get("ja_registrada"))
        peca = achadas["pecas"][0] if achadas["pecas"] and not ja else ""
        atual = {"peca": peca, "pecas": [] if ja else achadas["pecas"], "provavel": achadas["provavel"],
                 "sugeridas": achadas["pecas"] if ja else [], "arquivo": achadas["arquivo"],
                 "gcode": st.get("arquivo") or "", "inicio": time.time(), "visto": True, "por": "fora",
                 "chave": self._chave(peca)}
        caminho = self._arquivo_local(atual)
        if caminho:
            atual.update(info_do_fatiado(caminho))
        self._marcar_inicio(atual, st)
        if peca:
            log.info("impressão começada fora do Selecta: %s → %s%s", atual["gcode"], ", ".join(atual["pecas"]),
                     " (provável)" if atual["provavel"] else "")
        return atual

    def verificar(self):
        """Uma rodada do acompanhamento (o laço chama a cada poucos segundos)."""
        try:
            st = self._status()
        except ErroDados:
            return None
        agora = st["estado"]
        self._estado_ant = agora
        cfg = self.config
        atual = self._cfg("impressao_atual") or None
        if (agora in ATIVOS and atual and not atual.get("visto") and st.get("arquivo") and atual.get("gcode")
                and os.path.basename(str(st["arquivo"])).lower() != os.path.basename(str(atual["gcode"])).lower()):
            # mandado pelo Selecta, mas a impressora começou outro arquivo (mandado por fora): vale o que ela imprime
            log.warning("mandei %s, mas a impressora está imprimindo %s", atual.get("gcode"), st["arquivo"])
            for p in atual.get("pecas") or ([atual["peca"]] if atual.get("peca") else []):
                try:
                    self.repo.fila_atualizar(p, {"Status": "fatiado"}, None, autor="programa", origem="KX-Bridge")
                except Exception:  # noqa: BLE001
                    log.exception("não consegui voltar %s para fatiado", p)
            atual = None
        if agora in ATIVOS and not atual and cfg is not None:
            atual = self._comecou_fora(st)
            cfg["impressao_atual"] = atual
        if agora in ATIVOS and atual:
            self._fins = 0
            if not atual.get("visto"):
                # primeira vez que a ponte mostra a impressão andando: o tempo real conta daqui
                atual["visto"] = True
                atual["inicio"] = time.time()
                self._marcar_inicio(atual, st)
                if cfg is not None:
                    cfg["impressao_atual"] = atual
            elif "prog_ini" not in atual:
                self._marcar_inicio(atual, st)  # impressão acompanhada desde antes da princ-v21
        if agora in ATIVOS and atual:
            # princ-v13 (D3): guarda até onde chegou, para reconhecer o fim quando a ponte pula o "complete"
            atual["ult_prog"] = st.get("progresso") or 0
            atual["ult_camada"], atual["camadas"] = st.get("camada") or 0, st.get("camadas") or 0
        if atual and atual.get("visto") and (agora in ATIVOS or agora in FIM):
            # C5: o tempo da ponte; no "complete" ela ainda mostra o tempo final, que vale mais que a última leitura
            dur = max(st.get("total_s") or 0, st.get("duracao_s") or 0)
            if dur:
                atual["dur_s"] = max(atual.get("dur_s") or 0, dur)
        if agora == "printing" and atual:
            try:
                self._durante(st, atual)
            except Exception:  # noqa: BLE001
                log.exception("erro nas fotos da impressão")
        if not atual or agora not in FIM:
            return None
        if not atual.get("visto"):
            # enviado, mas a ponte ainda não mostrou "imprimindo": não é fim (o "complete" pode ser da impressão anterior)
            if self._cancelar_pedido or time.time() - (atual.get("enviado") or atual.get("inicio") or 0) > ESPERA_INICIO:
                return self._nao_comecou(atual)
            return None
        self._fins += 1
        if agora not in FIM_CERTO and not self._cancelar_pedido and self._fins < LEITURAS_FIM:
            return None  # um "standby" isolado no meio da impressão não encerra nada
        self._fins = 0
        return self._fim(atual, agora)

    def _historico(self, gcode):
        """C3/C5: o último trabalho do histórico da ponte com esse arquivo, se ela tiver o /server/history/list do
        Moonraker: {"resultado", "segundos"}. None se não tiver ou não achar."""
        if not getattr(self, "url", None):
            return None
        try:
            r = self._req("/server/history/list?limit=3&order=desc", prazo=3)
        except ErroDados:
            return None
        jobs = r.get("jobs") if isinstance(r, dict) else None
        alvo = os.path.basename(str(gcode or "")).lower()
        for j in jobs if isinstance(jobs, list) else ():
            if not isinstance(j, dict) or (alvo and os.path.basename(str(j.get("filename") or "")).lower() != alvo):
                continue
            fim = _num(j.get("end_time"))
            if fim and abs(time.time() - fim) > 30 * 60:
                continue  # é de outra vez que o mesmo arquivo foi impresso
            return {"resultado": ESTADOS_HISTORICO.get(str(j.get("status") or "")),
                    "segundos": _num(j.get("total_duration")) or _num(j.get("print_duration"))}
        return None

    def _fim(self, atual, agora):
        cfg = self.config
        resultado = FIM[agora]
        cancelou_aqui = self._cancelar_pedido
        self._cancelar_pedido = False
        ult_prog, ult_camada, camadas = atual.get("ult_prog") or 0, atual.get("ult_camada") or 0, atual.get("camadas") or 0
        andou = ult_prog > (atual.get("prog_ini") or 0) + 0.005 or ult_camada > (atual.get("camada_ini") or 0)
        decorrido = time.time() - (atual.get("inicio") or time.time())
        dur = atual.get("dur_s") or 0
        tempo_s, fonte = (dur, "ponte") if dur > 60 else (decorrido, "relógio do Selecta")
        prev = atual.get("previsao_s") or 0
        passou_metade = not prev or tempo_s >= METADE * prev
        duvida = ""
        # princ-v13 (D3, conferido em 2026-11-26): no fim a v0.9.29 mostra "complete" só 2 a 4 s e volta para
        # "standby"; a leitura de 5 em 5 s quase sempre perde. "standby" depois da última camada ou de 99% é fim,
        # desde que a impressão tenha andado (C3).
        if agora == "standby" and not cancelou_aqui and (ult_prog >= 0.99 or (camadas and ult_camada >= camadas)):
            if andou and passou_metade:
                resultado = "concluída"
            else:
                duvida = ("a ponte mostrou o fim, mas a impressão não andou enquanto o Selecta olhava (contadores da "
                          "impressão anterior?)" if not andou else
                          f"a ponte mostrou o fim com {round(tempo_s / 60)} min, menos da metade dos "
                          f"{round(prev / 60)} min previstos")
        elif resultado == "concluída" and not andou and not passou_metade:
            resultado = "cancelada"
            duvida = "a ponte disse concluída, mas a impressão não andou e não chegou à metade do tempo previsto"
        hist = self._historico(atual.get("gcode"))
        if hist:
            if hist.get("resultado") and hist["resultado"] != resultado:
                log.info("o histórico da ponte diz %s (eu tinha %s)", hist["resultado"], resultado)
                resultado, duvida = hist["resultado"], ""
            if hist.get("segundos", 0) > 60:
                tempo_s, fonte = hist["segundos"], "histórico da ponte"
        # C2: mexer pelo painel ou calibrar aparece como "imprimindo" e não é impressão
        if (atual.get("por") == "fora" and resultado != "falhou"
                and (not atual.get("gcode") or (tempo_s < TOQUE_CURTO and ult_prog <= 0.001 and not ult_camada))):
            log.info("ignorado (não é impressão): %s, %s s", atual.get("gcode") or "sem arquivo", round(tempo_s))
            if cfg is not None:
                cfg["impressao_atual"] = None
            return None
        caminho = self._arquivo_local(atual)
        fios = filamentos_do_arquivo(caminho) if caminho else []
        fator = 1.0 if resultado == "concluída" else max(0.0, min(1.0, ult_prog))
        evento = {"resultado": resultado, "peca": atual.get("peca", ""), "pecas": atual.get("pecas") or
                  ([atual["peca"]] if atual.get("peca") else []), "provavel": bool(atual.get("provavel")),
                  "sugeridas": atual.get("sugeridas") or [], "arquivo": atual.get("arquivo", ""),
                  "gcode": atual.get("gcode", ""), "minutos": round(tempo_s / 60), "fonte_tempo": fonte,
                  "quando": time.strftime("%Y-%m-%d %H:%M"), "data": time.strftime("%Y-%m-%d"),
                  "progresso": round(ult_prog, 3), "camada": ult_camada, "camadas": camadas,
                  "temps": {"c1": atual.get("temps_c1"), "depois": atual.get("temps_depois")},
                  "mapa": atual.get("mapa"), "consumo": consumo_do_fatiado(fios, atual.get("mapa"), self.rolos_slots(), fator),
                  "gramas_fatiado": round(sum(f["gramas"] for f in fios), 2), "fator": round(fator, 3),
                  "previsao_min": round(prev / 60) if prev else None, "trocas": atual.get("trocas") or 0,
                  "duvida": duvida, "por": atual.get("por") or "selecta"}
        chave = atual.get("chave") or self._chave(atual.get("peca"))
        evento["chave"] = chave
        evento["foto"] = self._guardar_foto(PASTA_FOTOS, chave + "_fim.jpg")  # F4
        if atual.get("quadros"):
            threading.Thread(target=self._montar_video, args=(chave,), daemon=True).start()
        if cfg is not None:
            self._novo_evento(evento)
            cfg["impressao_atual"] = None
        log.info("impressão terminou: %s", {k: evento[k] for k in ("resultado", "peca", "gcode", "minutos", "duvida")})
        if self.avisos is not None:  # A11: Telegram, se configurado
            tipo = {"concluída": "terminou", "falhou": "falhou", "cancelada": "cancelada"}.get(evento["resultado"], "terminou")
            nome = evento["peca"] or evento["gcode"] or "impressão"
            self.avisos.avisar(tipo, f"{nome}: {evento['resultado']} ({evento['minutos']} min).")
        return evento

    def _nao_comecou(self, atual):
        """O arquivo foi enviado e a impressora não começou: a peça volta para "fatiado" e a tela explica o que fazer."""
        cfg = self.config
        cancelada = self._cancelar_pedido
        self._cancelar_pedido = False
        self._fins = 0
        peca = atual.get("peca", "")
        pecas = atual.get("pecas") or ([peca] if peca else [])
        evento = {"resultado": "não começou", "peca": peca, "pecas": pecas, "arquivo": atual.get("arquivo", ""),
                  "gcode": atual.get("gcode", ""), "minutos": 0, "quando": time.strftime("%Y-%m-%d %H:%M"),
                  "data": time.strftime("%Y-%m-%d"), "cancelada": cancelada, "chave": atual.get("chave") or self._chave(peca)}
        for p in pecas:
            try:
                self.repo.fila_atualizar(p, {"Status": "fatiado"}, None, autor="programa", origem="KX-Bridge")
            except Exception:  # noqa: BLE001
                log.exception("não consegui voltar %s para fatiado", p)
        if cfg is not None:
            self._novo_evento(evento)
            cfg["impressao_atual"] = None
        log.warning("a impressora não começou: %s", evento)
        if self.avisos is not None and not cancelada:
            self.avisos.avisar("falhou", f"{peca or evento['gcode'] or 'impressão'}: enviei o arquivo e a Kobra X não começou. "
                                         "Confira a tela da impressora.")
        return evento

    def iniciar(self):
        """Laço em segundo plano; liga a ponte junto se o usuário pediu."""
        if self.config is not None and self.config["ponte_auto"] and self.instalada():
            threading.Thread(target=self._ligar_silencioso, daemon=True).start()
        self._thread = threading.Thread(target=self._laco, daemon=True)
        self._thread.start()

    def _ligar_silencioso(self):
        try:
            self.ligar()
        except Exception:  # noqa: BLE001
            log.exception("não consegui ligar o KX-Bridge")

    def _laco(self):
        while not self._parar.wait(self.intervalo):
            try:
                self.verificar()
            except Exception:  # noqa: BLE001
                log.exception("erro acompanhando a impressora")

    def encerrar(self):
        self._parar.set()
        self.desligar()
