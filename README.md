<p align="center"><img src="apresentacao/banner.png" alt="Selecta 3D: organizador de impressão 3D" width="100%"></p>

# Selecta 3D

Programa para Windows que organiza a impressão 3D de quem tem uma **Anycubic Kobra X**: fila de peças, estoque de filamentos, compras, projetos, referências de outros sites, estimativas e histórico de impressões. Tudo fica em arquivos de texto (`.md`) numa pasta sua; não há conta, nuvem nem banco de dados.

> [!IMPORTANT]
> **Projeto pessoal, compartilhado para testes e como referência para outros projetos.** Eu não dou suporte ao programa para outras pessoas: issues e pedidos podem ficar sem resposta, e não há garantia.
>
> Para adaptar o Selecta 3D à sua impressora e à sua rotina de impressão 3D, use um agente de IA como o **[Claude Code](https://claude.com/claude-code)** ou o **[Codex](https://openai.com/codex)**: aponte o agente para este repositório e para a sua pasta de impressão, e peça as mudanças que quiser. É assim que o programa é feito e mantido. Os dados são arquivos `.md` legíveis justamente para que você e o agente possam ler e editar as mesmas tabelas.

> [!WARNING]
> Imprimir pela rede (KX-Bridge) é usado todo dia aqui com uma Kobra X desde novembro de 2026 (KX-Bridge v0.9.29, firmware 1.1.5.8). A detecção de falhas pela câmera **ainda é experimental**.

## Como é

| | |
|---|---|
| ![Painel](apresentacao/tela_painel.png) | ![Fila](apresentacao/tela_fila.png) |
| **Painel:** a peça da vez como etiqueta de disco, com os passos (modelo, fatiar, imprimir, registrar), as cores e os rolos a carregar. | **Fila:** agrupada pelos dias do plano, com miniatura, cores, gramas, tempo e custo estimados. |
| ![Estoque](apresentacao/tela_estoque.png) | ![Projetos](apresentacao/tela_projetos.png) |
| **Estoque:** rolos com tara e preço, e a previsão por cor (o que a fila pede × o que sobra). | **Projetos:** peças, arquivos 3D, materiais e compras de cada projeto, com o prazo. |

![Próxima impressão](apresentacao/tela_proxima.png)

**Próxima impressão:** os passos para a próxima peça fatiada, na ordem: esperar a impressão de agora, registrar a que terminou, tirar as peças, limpar a mesa, trocar o filamento dos slots (qual rolo sai e qual entra) e mandar imprimir. Funciona também no celular.

![Arquivos](apresentacao/tela_arquivos.png)

**Arquivos:** os modelos da pasta com prévia 3D nas cores do 3MF, versão, peça da fila e licença.

![Reggae Slicer](apresentacao/tela_fatiador.png)

**Reggae Slicer:** sem fatiador na pasta, a aba mostra como ligar o Reggae Slicer (ou o OrcaSlicer). *(Capturas feitas com dados de demonstração por `apresentacao/gerar_capturas.py`.)*

## Instalar

1. Baixe o `Selecta3D.zip` da versão mais nova em **Releases** (lado direito desta página).
2. Extraia numa pasta sua (ex.: `Documentos\Programas\Selecta3D`). Não precisa instalar Python.
3. Abra `Selecta3D.exe`. Na primeira vez o Windows pode avisar "O Windows protegeu o computador": clique em **Mais informações → Executar assim mesmo** (o programa não é assinado).
4. Para fixar: com o programa aberto, botão direito no ícone dele na barra de tarefas → **Fixar na barra de tarefas**.

Precisa do **Microsoft Edge WebView2** (já vem no Windows 10 e 11 atualizados).

## Onde ficam os seus dados

Na primeira vez o programa cria a pasta **`Documentos\Selecta 3D`** com os arquivos vazios:

| Arquivo | O que guarda |
|---|---|
| `fila-impressao.md` | peças a imprimir, status e histórico |
| `estoque.md` | rolos de filamento, insumos e movimentações |
| `compras.md` | compras e prazos |
| `projetos.md` | projetos e materiais |
| `impressoes.md` | estimativas do fatiador e impressões feitas |
| `modelos.md` | origem e licença dos modelos |
| `impressora.md`, `diario.md` | anotações suas |

Ponha os arquivos 3D (STL, 3MF…) dentro dessa pasta, em subpastas: a tela **Arquivos** procura ali. Para usar outra pasta, feche o programa e mude `"raiz"` em `%LOCALAPPDATA%\Organizador3D\config.json`. Antes de cada gravação o programa guarda uma cópia do `.md` em `PROGRAMAS\SELECTA-3D\backup\` dentro da pasta de dados.

Fechar a janela deixa o programa perto do relógio (para o celular e a extensão funcionarem). Para fechar de vez: botão direito no ícone perto do relógio → **Sair do Selecta 3D**.

## O que funciona sem nada além do programa

Fila, estoque (com previsão de filamento por cor e pesagem na balança), compras, projetos, referências, busca em sites de modelos, arquivos com prévia 3D, estimativas e registro de impressões com custo.

## Opcional

- **Fatiador ([Reggae Slicer](https://github.com/vicenzobz/reggae-slicer)):** fatia as peças da fila e guarda a estimativa (gramas por cor, tempo, custo), abre os modelos e mostra a fila e o estoque na página inicial dele. A aba **Reggae Slicer** explica como ligá-lo: baixar e extrair em `Documentos\Selecta 3D\PROGRAMAS\REGGAE-SLICER\reggae-slicer`. O Reggae Slicer é um fork do OrcaSlicer 2.5.3, e o OrcaSlicer oficial portátil também funciona (em `…\REGGAE-SLICER\orca-oficial`). Os perfis da Kobra X já vêm com o Selecta 3D. Um fatiado que não é de nenhuma peça (um arquivo baixado, por exemplo) entra na fila pelo botão **Pôr na fila**.
- **Imprimir pela rede e acompanhar a impressão:** precisa do [KX-Bridge](https://gitea.it-drui.de/viewit/KX-Bridge-Release) instalado (projeto da comunidade, GPL-3.0). Ao mandar imprimir, o Selecta confere o material, deixa escolher o slot e reordena os filamentos conforme os rolos que estão em cada slot, sem fatiar de novo. A peça passa sozinha para "imprimindo" e, no fim, o registro já vem com o tempo e as gramas do fatiado. Sem o KX-Bridge, o cartão da Kobra X fica sem conexão e o resto funciona.
- **Celular:** botão Celular no menu (mesma rede Wi-Fi; fora de casa, com Tailscale).
- **Extensão do navegador** (pasta `extensao` do zip): salva a página aberta como referência, projeto ou compra. Instruções em `extensao/LEIA-ME.md`.
- **Avisos pelo Telegram:** configuráveis dentro do programa.
- **Detecção de falhas pela câmera:** experimental, precisa de Docker e de rodar `deteccao/instalar_deteccao.ps1` da versão em código.

## Para quem quer rodar pelo código

Python 3.11 e `python -m pip install pywebview pystray pillow`; depois `python selecta3d.pyw` (`--raiz PASTA` escolhe a pasta de dados). Para gerar o zip: `empacotar\empacotar.ps1`. Cada etiqueta `v*` enviada ao GitHub gera o zip em Releases pelo GitHub Actions. As imagens deste README saem de `apresentacao/gerar_capturas.py` (Playwright).

`selecta.py` é um comando local para um agente de IA (como o Claude Code) usar o Selecta 3D aberto no mesmo PC pelo mesmo caminho da tela: `estado`, `proxima`, `imprimir` (só com `--confirmo`), `trocar` (o rolo que entrou num slot), `pendentes` e `registrar`. Exemplos no começo do arquivo.

O fatiador que conversa com o Selecta 3D é o [Reggae Slicer](https://github.com/vicenzobz/reggae-slicer), um fork do OrcaSlicer (também sem suporte); o OrcaSlicer oficial funciona.

## Licença

MIT (arquivo `LICENSE`).

## Licenças de terceiros

Perfis da Kobra X em `perfis-kobra-x/`: perfis oficiais do OrcaSlicer 2.5.2 (iguais na 2.5.3), com a herança resolvida e a mesa a 65 °C na 1ª camada nos filamentos PLA (mudanças descritas em `perfis-kobra-x/LEIA-ME.md`), sob a AGPL-3.0 (texto em `perfis-kobra-x/LICENSE-AGPL-3.0.txt`). three.js (MIT), QR Code Generator de Kazuhiko Arase (MIT) e fontes Archivo, Archivo Narrow, Barlow Condensed, Bowlby One, Inter e JetBrains Mono (SIL Open Font License), em `ui/vendor/`.

O `Selecta3D.exe` leva junto o Python e as bibliotecas pywebview, pystray, Pillow e pythonnet, cada uma com a sua licença. O zip traz o texto de cada uma na pasta `licencas/`, gerada por `empacotar/licencas.py`.
