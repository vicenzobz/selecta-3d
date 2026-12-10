'use strict';
// Selecta 3D — interface, parte 23: 23-proxima.js (princ-v21, M1 e M5 da revisão de 2026-12-02).
// Aba "Próxima impressão": os passos das antigas páginas passo_a_passo/*.html, agora gerados pela fila
// (a primeira peça fatiada), pelo fatiado (filamentos e gramas) e pelos rolos que o estoque diz estarem nos slots.
// O servidor calcula tudo (app/proxima.py); aqui só desenha e manda as ações. No celular, imprimir só no Wi-Fi de casa.
const PROX = { plano: null, peca: '', arquivo: '', marcados: {}, carregando: false, marca: '', quando: 0, enviando: false, erro: '' };

async function carregarProxima(forcar = false) {
  if (PROX.carregando || !E.dados) return;
  PROX.carregando = true;
  try {
    PROX.plano = await api('/api/proxima/plano', { peca: PROX.peca, arquivo: PROX.arquivo });
    PROX.erro = '';
    if (PROX.plano.peca && PROX.plano.peca !== PROX.marcados._peca) PROX.marcados = { _peca: PROX.plano.peca };
  } catch (e) {
    PROX.erro = e.message;
    if (PROX.peca && /não tem fatiado|já foi impressa/.test(e.message)) { PROX.peca = ''; PROX.arquivo = ''; }
  }
  PROX.carregando = false;
  PROX.quando = Date.now();
  if (E.aba === 'proxima') pintarProxima(forcar);
}

// chamada a cada leitura da impressora (5 s): pede o plano de novo quando algo mudou ou a cada 30 s
function pintarProxima(redesenhar = false) {
  const el = $('#proxima');
  if (!el) return;
  const st = IMP.estado || {};
  const marca = [(st.impressora || {}).estado, st.aguardando_inicio, (st.eventos || []).map(chaveFim).join(','),
    JSON.stringify(st.rolos_slots || {}), (st.slots || []).map((s) => `${s.slot}${s.carregado}`).join('')].join('|');
  if ((marca !== PROX.marca || Date.now() - PROX.quando > 30000) && !PROX.carregando) {
    PROX.marca = marca;
    carregarProxima();
  }
  const h = htmlProxima();
  if (redesenhar || el._h !== h) {
    const foco = document.activeElement && document.activeElement.id;
    el._h = h;
    el.innerHTML = h;
    if (foco && document.getElementById(foco)) document.getElementById(foco).focus();
  }
}

function telaProxima() {
  setTimeout(() => { if (!PROX.plano || Date.now() - PROX.quando > 5000) carregarProxima(true); else pintarProxima(true); }, 0);
  return `${cabecalho('Próxima impressão', 'Os passos para a próxima peça da fila, na ordem. O Selecta confere a impressora, os slots e o estoque; você só marca o que fez com as mãos.')}
    <section class="cartao proxima" id="proxima">${htmlProxima()}</section>`;
}

const bolinhaHex = (hex, titulo = '') => `<span class="bolinha" style="background:${esc(hex || 'transparent')}" title="${esc(titulo)}"></span>`;
const roloTexto = (id) => { const r = linhas('filamentos').find((x) => x.ID === id); return r ? `${bolinhaHex(r.Hex, r.Cor)}<b>${esc(r.Cor)}</b> <small>(${esc(r.ID)})</small>` : (id ? esc(id) : 'nada'); };

function htmlProxima() {
  const p = PROX.plano;
  if (!p) return PROX.erro ? `<div class="faixa-aviso">${esc(PROX.erro)}</div>` : '<div class="vazio">Lendo a fila e a impressora…</div>';
  const st = IMP.estado || {};
  const remoto = E.dados && E.dados.remoto;
  const casa = !remoto || st.rede_de_casa;
  const passos = p.passos || [];
  const feitoMarcado = (id) => !!PROX.marcados[id];
  const pronto = (s) => (s.marcar ? feitoMarcado(s.id) : s.feito);
  const r = p.peca ? acharFila(p.peca) : null;
  const pct = Math.round((p.progresso || 0) * 100);
  const cab = p.peca ? `<div class="prox-peca">
      ${r ? miniHtml(arquivoDe(String(r['Arquivo (caminho relativo)'] || '').replace(/`/g, '').trim()), 'pequena') : ''}
      <div><div class="prox-id">${esc(p.peca)} · ${esc(p.nome || (r && r['Peça']) || '')}</div>
        <div class="linha-2 cores">${bolinhas(p.cores)}<span class="texto-cor">${esc(p.cores || '')}</span></div>
        <div class="linha-2">${p.estimativa_texto ? `≈ ${esc(p.estimativa_texto)}` : ''}${p.gramas ? ` · ${fmtNum(p.gramas, 0)} g` : ''}${p.trocas_cor ? ` · ${p.trocas_cor} trocas de cor` : ''}</div>
        ${(p.juntas || []).length ? `<div class="linha-2">Na mesma mesa: <b>${esc(p.juntas.join(', '))}</b></div>` : ''}</div></div>` : '';
  const outras = (p.candidatas || []).filter((c) => c.id !== p.peca);
  const escolher = (p.candidatas || []).length > 1 || (p.variantes || []).length > 1 ? `<div class="prox-escolha">
      ${(p.candidatas || []).length > 1 ? `<label>Outra peça<select class="seletor" id="prox-peca" data-prox="peca"><option value="">${p.peca ? `${esc(p.peca)} (a próxima da fila)` : '— escolha —'}</option>
        ${outras.map((c) => `<option value="${esc(c.id)}" ${c.id === PROX.peca ? 'selected' : ''}>${esc(c.id)} · ${esc(c.peca)} (${esc(c.status)})</option>`).join('')}</select></label>` : ''}
      ${(p.variantes || []).length > 1 ? `<div class="prox-variantes"><b>Qual versão?</b>${p.variantes.map((v) => `<label class="marcar-linha"><input type="radio" name="prox-var" data-prox="arquivo" value="${esc(v)}" ${v === p.arquivo ? 'checked' : ''}> ${esc(nomeArquivo(v))}</label>`).join('')}</div>` : ''}
    </div>` : '';

  const passoHtml = (s, i) => {
    let corpo = '';
    if (s.id === 'esperar' && p.ocupada) {
      const im = p.imprimindo || {};
      corpo = p.aguardando_inicio ? '<p>Mandado; esperando a Kobra X aquecer e começar.</p>'
        : `<p>Imprimindo <b>${esc((im.pecas || []).join(' + ') || im.peca || im.gcode || '')}</b>: ${pct}%${p.camadas ? `, camada ${p.camada || 0} de ${p.camadas}` : ''}${p.restante_min != null ? `, faltam ≈ ${minutosTexto(p.restante_min)}` : ''}.</p>
          <div class="kx-barra"><i style="width:${pct}%;--p:${pct}%"></i></div>`;
    } else if (s.id === 'registrar' && (p.pendentes || []).length) {
      corpo = p.pendentes.map((ev) => {
        const g = (ev.consumo || []).reduce((t, c) => t + (c.gramas || 0), 0);
        const nome = ev.provavel ? `${esc(ev.peca)}? (provável)` : (ev.pecas || []).length ? esc(ev.pecas.join(' + ')) : `<i>peça desconhecida</i> (${esc(ev.gcode || '?')})`;
        const certa = ev.peca && !ev.provavel;
        // princ-v28: fim que já parece registrado por outro caminho (não trava o envio; a pessoa decide)
        const reg = ev.registrada;
        const botoes = reg ? `<button class="botao primario" data-prox-acao="tirar" data-chave="${esc(ev.chave)}">Tirar da lista</button>
            <button class="botao" data-prox-acao="outra" data-chave="${esc(ev.chave)}">Foi outra impressão</button>`
          : `${certa ? `<button class="botao primario" data-prox-acao="certo" data-chave="${esc(ev.chave)}">Deu certo: registrar</button>
            <button class="botao" data-prox-acao="problema" data-chave="${esc(ev.chave)}">Deu problema</button>`
            : `<button class="botao primario" data-prox-acao="qual" data-chave="${esc(ev.chave)}">Dizer qual peça foi</button>`}
            <button class="botao" data-prox-acao="detalhes" data-chave="${esc(ev.chave)}">Conferir os gramas</button>`;
        return `<div class="prox-fim">
          ${ev.foto ? `<img class="prox-foto" src="/api/imagem?caminho=${encodeURIComponent(ev.foto)}&t=${encodeURIComponent(TOKEN)}" alt="Foto do fim">` : ''}
          <div><b>${nome}</b> · ${esc(ev.resultado)} · ${minutosTexto(ev.minutos)}${g ? ` · ${fmtNum(g, 1)} g` : ''} · ${esc(ev.quando)}
          ${ev.duvida && !reg ? `<div class="faixa-aviso">Confira: ${esc(ev.duvida)}.</div>` : ''}
          ${reg ? `<p class="dica">A ${esc(ev.peca)} já tem registro em ${esc(reg.data)} (${esc(reg.texto)}). Se foi a mesma impressão, tire da lista: nada é descontado de novo.</p>` : ''}
          <div class="prox-botoes">${botoes}</div></div></div>`;
      }).join('');
    } else if (s.marcar) {
      corpo = `<p>${esc(s.texto || '')}</p><label class="marcar-linha"><input type="checkbox" data-prox-marcar="${esc(s.id)}" ${feitoMarcado(s.id) ? 'checked' : ''}> Feito</label>`;
    } else if (s.id === 'filamentos') {
      const trocas = p.trocas || [];
      corpo = (p.sem_cor ? '<div class="faixa-aviso">Este fatiado é de antes da correção das cores: confira na tela da impressora se cada slot tem a cor certa (filamento 1 no slot 1).</div>' : '')
        + (p.faltam || []).map((f) => `<div class="faixa-aviso">Não achei no estoque um rolo para o filamento ${esc(f)}.</div>`).join('')
        + (p.vazios || []).map((v) => `<div class="faixa-aviso">Carregue ${esc(v.texto)} (a impressora diz que o slot está vazio). O passo fica feito sozinho quando ela reconhecer o filamento.</div>`).join('')
        + trocas.map((t) => `<div class="prox-troca"><span class="slot-n">Slot ${t.slot}</span>
            <span>sai ${roloTexto(t.sai)}</span><b class="seta-slot">→</b><span>entra ${roloTexto(t.entra)}</span>
            <button class="botao primario" data-prox-acao="troquei" data-slot="${t.slot}" data-rolo="${esc(t.entra)}">Já troquei</button></div>`).join('')
        + `<ul class="prox-slots">${(p.linhas || []).map((l) => `<li class="${l.ok ? '' : 'ruim'}">${bolinhaHex(l.hex, l.cor)}<b>${esc(l.cor || '?')}</b> ${fmtNum(l.gramas, 1)} g → slot ${l.slot}${l.ok ? ' ✓' : ''}</li>`).join('')}</ul>`
        + (p.mapa ? '<p class="dica">O fatiado pede outra ordem de slots: o Selecta manda cada cor para o slot da lista acima no envio, sem fatiar de novo.</p>' : '');
    } else if (s.id === 'imprimir') {
      const marcadosOk = passos.filter((x) => x.marcar).every((x) => feitoMarcado(x.id));
      const pode = p.pode_imprimir && marcadosOk && casa && !PROX.enviando;
      const motivo = !casa ? 'Pelo Tailscale não dá para mandar imprimir; no Wi-Fi de casa, sim.'
        : !p.pode_imprimir ? p.motivo : !marcadosOk ? 'Marque os passos 3 e 4.' : '';
      corpo = `<button class="botao primario grande" data-prox-acao="imprimir" ${pode ? '' : 'disabled'}>${PROX.enviando ? 'Enviando…' : `Imprimir ${esc(p.peca)}${(p.juntas || []).length ? ' + ' + esc(p.juntas.join(' + ')) : ''}`}</button>
        ${motivo ? `<p class="dica">${esc(motivo)}</p>` : '<p class="dica">Fique por perto nos primeiros minutos. Na 1ª camada sai uma foto; confira se grudou bem.</p>'}`;
    }
    const ok = pronto(s);
    return `<li class="prox-passo ${ok ? 'feito' : ''} ${!ok && passos.slice(0, i).every(pronto) ? 'agora' : ''}">
      <div class="prox-n">${ok ? '✓' : i + 1}</div><div><h3>${esc(s.titulo)}</h3>${corpo}</div></li>`;
  };
  return `${PROX.erro ? `<div class="faixa-aviso">${esc(PROX.erro)}</div>` : ''}
    ${cab}${escolher}
    ${!p.peca ? `<div class="vazio">${esc(p.motivo || 'Nada para imprimir agora.')}</div>` : ''}
    ${!p.online ? '<div class="faixa-aviso">A ponte da Kobra X está desligada. No PC: Painel → cartão Kobra X → Ligar a ponte.</div>' : ''}
    <ol class="prox-passos">${passos.map(passoHtml).join('')}</ol>`;
}

async function proximaAcao(b) {
  const p = PROX.plano || {};
  const acao = b.dataset.proxAcao;
  const ev = (p.pendentes || []).find((x) => x.chave === b.dataset.chave) || eventosKX().find((x) => chaveFim(x) === b.dataset.chave);
  try {
    if (acao === 'certo') {
      b.disabled = true;
      const r = await api('/api/proxima/registrar', { chave: b.dataset.chave, deu_certo: true });
      aviso(`${(r.pecas || [r.peca]).join(' + ')} registrada: ${fmtNum(r.gramas || 0, 1)} g descontados do estoque.`);
      await carregar();
    } else if (acao === 'problema') {
      return abrirModal({
        titulo: 'O que deu errado?', sub: `${(ev && (ev.pecas || []).join(' + ')) || ''} · fica registrada como falha`,
        corpo: '<label class="inteiro">O que aconteceu<textarea id="prox-motivo" placeholder="ex.: descolou da mesa, manchou a letra, parou no meio"></textarea></label>',
        acoes: [{ rotulo: 'Cancelar' }, { rotulo: 'Registrar como falha', primario: true, fn: async () => {
          const motivo = $('#prox-motivo').value.trim();
          if (!motivo) { aviso('Escreva o que aconteceu.', true); throw new Error('sem motivo'); }
          await api('/api/proxima/registrar', { chave: b.dataset.chave, deu_certo: false, motivo });
          aviso('Registrada como falha.');
          await carregar(); carregarProxima(true);
          return true;
        } }],
      });
    } else if (acao === 'tirar') {
      b.disabled = true;
      await api('/api/impressora/visto', { chave: b.dataset.chave });
      aviso('Tirei esse fim da lista.');
      await atualizarImpressora();
    } else if (acao === 'outra') {
      if (ev && ev.peca) return registrarFimKX(ev.peca, ev);
    } else if (acao === 'qual' || acao === 'detalhes') {
      if (!ev) return;
      if (acao === 'detalhes' && ev.peca && !ev.provavel) return registrarFimKX(ev.peca, ev);
      return avisarFimKX(ev);
    } else if (acao === 'troquei') {
      b.disabled = true;
      await api('/api/proxima/trocar', { slot: Number(b.dataset.slot), rolo: b.dataset.rolo });
      aviso(`Slot ${b.dataset.slot}: estoque atualizado.`);
      await carregar();
      await atualizarImpressora();
    } else if (acao === 'imprimir') {
      PROX.enviando = true; pintarProxima(true);
      try {
        const r = await api('/api/proxima/imprimir', { peca: p.peca, arquivo: p.arquivo, conferido: true });
        const usados = new Set((p.linhas || []).map((l) => String(l.filamento)));
        const ordem = Object.entries(r.mapa || {}).filter(([f]) => usados.has(String(f)));
        aviso(`Enviado${ordem.length ? ` com a ordem dos slots trocada (${ordem.map(([f, s]) => `filamento ${f} → slot ${s}`).join(', ')})` : ''}. Esperando a Kobra X aquecer e começar.`);
        PROX.marcados = {}; PROX.peca = ''; PROX.arquivo = '';
      } finally { PROX.enviando = false; }
      await carregar();
      setTimeout(atualizarImpressora, 800);
    }
  } catch (e) {
    aviso(e.message, true);
    // sem rolo no slot, peça provável etc.: a janela completa de registro resolve. Conflito (409: já registrado ou
    // tirado da lista em outra tela) não abre a janela: era o convite para registrar de novo (princ-v28)
    if (acao === 'certo' && ev && e.status !== 409) setTimeout(() => avisarFimKX(ev), 150);
  }
  carregarProxima(true);
}

document.addEventListener('click', (ev) => {
  const b = ev.target.closest && ev.target.closest('[data-prox-acao]');
  if (b && !b.disabled) { ev.preventDefault(); proximaAcao(b); }
});
document.addEventListener('change', (ev) => {
  const el = ev.target;
  if (el.dataset && el.dataset.proxMarcar) { PROX.marcados[el.dataset.proxMarcar] = el.checked; pintarProxima(true); return; }
  if (el.dataset && el.dataset.prox === 'peca') { PROX.peca = el.value; PROX.arquivo = ''; carregarProxima(true); return; }
  if (el.dataset && el.dataset.prox === 'arquivo') { PROX.arquivo = el.value; carregarProxima(true); }
});
