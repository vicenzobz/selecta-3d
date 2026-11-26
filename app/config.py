"""Configuração local do programa (fora da pasta compartilhada): token de acesso e acesso pelo celular."""
import json
import logging
import os
import secrets
import tempfile
import threading
import time

log = logging.getLogger("organizador")


class Configuracao:
    """config.json em %LOCALAPPDATA%\\Organizador3D. Várias partes do programa gravam ao mesmo tempo (a tela, o
    acompanhamento da impressora, a detecção), então toda leitura e gravação passa pela mesma trava.

    Um config.json estragado não é sobrescrito: vira config.json.ruim e o programa volta para a última cópia boa
    (config.json.bak, guardada a cada abertura). Sem cópia boa, começa do zero, como na primeira vez."""

    def __init__(self, pasta):
        self.caminho = os.path.join(pasta, "config.json")
        self.copia = self.caminho + ".bak"
        self._trava = threading.RLock()
        self._recuperado = False  # o config.json estava estragado: grava de novo o que foi recuperado
        self.dados = self._carregar()
        mudou = self._recuperado
        if not isinstance(self.dados.get("token"), str) or len(self.dados["token"]) < 20:
            self.dados["token"] = secrets.token_urlsafe(18)
            mudou = True
        self.dados.setdefault("porta_celular", 8765)
        self.dados.setdefault("celular", False)
        if mudou:
            self.salvar()

    def _ler(self, caminho):
        with open(caminho, encoding="utf-8") as f:
            dados = json.load(f)
        if not isinstance(dados, dict):
            raise ValueError("config.json não é um objeto JSON")
        return dados

    def _carregar(self):
        try:
            dados = self._ler(self.caminho)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            ruim = self.caminho + ".ruim"
            log.error("config.json ilegível (%s); guardado como %s", e, os.path.basename(ruim))
            self._recuperado = True
            try:
                os.replace(self.caminho, ruim)
            except OSError:
                pass
            try:
                return self._ler(self.copia)
            except (OSError, ValueError):
                return {}
        try:  # a cópia boa da última abertura, para voltar se este arquivo estragar
            with open(self.copia, "w", encoding="utf-8") as f:
                json.dump(dados, f, ensure_ascii=False, indent=2)
        except OSError:
            pass
        return dados

    def __getitem__(self, k):
        with self._trava:
            return self.dados.get(k)

    def __setitem__(self, k, v):
        with self._trava:
            self.dados[k] = v
            self.salvar()

    def salvar(self):
        with self._trava:
            pasta = os.path.dirname(self.caminho)
            os.makedirs(pasta, exist_ok=True)
            for tentativa in range(3):
                try:
                    texto = json.dumps(self.dados, ensure_ascii=False, indent=2)
                    break
                except RuntimeError:  # um dicionário de dentro mudando em outra linha de execução: tenta de novo
                    if tentativa == 2:
                        raise
                    time.sleep(0.05)
            fd, tmp = tempfile.mkstemp(prefix="config.", suffix=".tmp", dir=pasta)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(texto)
                for tentativa in range(10):
                    try:
                        os.replace(tmp, self.caminho)
                        return
                    except PermissionError:  # antivírus ou sincronização segurando o arquivo
                        time.sleep(0.1 * (tentativa + 1))
                raise PermissionError(f"não consegui gravar {self.caminho}")
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
