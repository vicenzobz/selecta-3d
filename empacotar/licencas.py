"""Junta os textos de licença do que vai dentro do Selecta3D.zip, para a pasta licencas/ do pacote.

Uso (o empacotar.ps1 chama depois do PyInstaller): python empacotar/licencas.py PASTA_DO_PACOTE

- O próprio Selecta 3D (LICENSE, MIT) e os perfis da Kobra X (AGPL-3.0).
- O Python (LICENSE.txt da instalação, que no Windows lista também OpenSSL, libffi, zlib e outros que vêm com ele).
- As bibliotecas pywebview, pystray e Pillow e tudo de que elas dependem no Windows, lidas do ambiente que empacotou.
"""
import importlib.metadata as md
import os
import re
import shutil
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
PROGRAMA = os.path.dirname(AQUI)
RAIZES = ("pywebview", "pystray", "pillow")
NOMES_LICENCA = re.compile(r"(?i)(^|/)(licen[cs]e|copying|notice|authors)[^/]*$")


def _nome(n):
    return re.sub(r"[-_.]+", "-", n).lower()


def _marcador_vale(req):
    """Requisito sem marcador, ou com marcador verdadeiro neste ambiente (o do empacotamento, Windows)."""
    if ";" not in req:
        return True
    try:
        from packaging.requirements import Requirement
        r = Requirement(req)
        return r.marker is None or r.marker.evaluate({"extra": ""})
    except Exception:  # noqa: BLE001  (sem packaging: na dúvida, inclui)
        return "extra ==" not in req


def dependencias(raizes=RAIZES):
    """Distribuições instaladas das raízes e de tudo de que elas dependem (sem os extras opcionais)."""
    vistas, fila = {}, list(raizes)
    while fila:
        n = _nome(fila.pop())
        if n in vistas:
            continue
        try:
            d = md.distribution(n)
        except md.PackageNotFoundError:
            continue
        vistas[n] = d
        for req in d.requires or []:
            if _marcador_vale(req):
                fila.append(re.split(r"[\s;<>=!~\[(]", req.strip(), maxsplit=1)[0])
    return vistas


def textos_da_distribuicao(d):
    """[(nome do arquivo, texto)] dos arquivos de licença de uma distribuição; sem eles, o campo License."""
    saida = []
    for f in d.files or []:
        if NOMES_LICENCA.search(str(f).replace("\\", "/")):
            try:
                saida.append((os.path.basename(str(f)), f.read_text(encoding="utf-8")))
            except (OSError, UnicodeDecodeError):
                pass
    if not saida:
        lic = d.metadata.get("License-Expression") or d.metadata.get("License") or ""
        classificadores = [c for c in d.metadata.get_all("Classifier") or [] if c.startswith("License ::")]
        texto = "\n".join(x for x in [lic, *classificadores] if x)
        if texto:
            saida.append(("LICENSE", texto + "\n"))
    return saida


def gerar(destino):
    pasta = os.path.join(destino, "licencas")
    os.makedirs(pasta, exist_ok=True)
    feitos = []
    shutil.copy(os.path.join(PROGRAMA, "LICENSE"), os.path.join(pasta, "selecta-3d_LICENSE.txt"))
    feitos.append("selecta-3d")
    shutil.copy(os.path.join(PROGRAMA, "perfis-kobra-x", "LICENSE-AGPL-3.0.txt"),
                os.path.join(pasta, "perfis-kobra-x_LICENSE-AGPL-3.0.txt"))
    feitos.append("perfis-kobra-x")
    python = os.path.join(sys.base_prefix, "LICENSE.txt")
    if os.path.isfile(python):
        shutil.copy(python, os.path.join(pasta, "python_LICENSE.txt"))
        feitos.append("python")
    for n, d in sorted(dependencias().items()):
        versao = d.metadata.get("Version", "")
        for arq, texto in textos_da_distribuicao(d):
            alvo = os.path.join(pasta, f"{n}-{versao}_{arq}" + ("" if arq.lower().endswith(".txt") else ".txt"))
            with open(alvo, "w", encoding="utf-8", newline="\n") as f:
                f.write(texto)
        feitos.append(f"{n} {versao}")
    return feitos


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.path.isdir(sys.argv[1]):
        sys.exit("uso: python empacotar/licencas.py PASTA_DO_PACOTE")
    print("Licenças em licencas/: " + ", ".join(gerar(sys.argv[1])))
