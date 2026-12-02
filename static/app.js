'use strict';

const $ = (id) => document.getElementById(id);
const numberBR = new Intl.NumberFormat('pt-BR', {maximumFractionDigits: 1});
const dateBR = new Intl.DateTimeFormat('pt-BR', {day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
let chartData = [];
let serviceMemoryHistory = [];
let printersExpanded = false;
let currentPrinting = null;
let printControlServer = null;
let serviceControls = {};
let serviceActionBusy = false;
let printActionBusy = false;
let historyInterface = null;
let selectedServer = "local";
let serverRotation = null;
let historyRequest = 0;
let servers = [];
const serverCards = new Map();
const alertSnapshots = new Map();
let browserStorage;
try { browserStorage = window.localStorage; } catch {}
const selectedServerKey = 'hnsp-monitor.selected-server.v1';
function rememberServer() {
  try { browserStorage?.setItem(selectedServerKey, selectedServer); } catch {}
}
const ignoredAlerts = MonitorAlertStore.create(browserStorage);

async function apiRequest(url, options = {}) {
  const response = await fetch(url, {cache:'no-store', ...options});
  if (response.status === 401 || response.status === 503) {
    const error = await response.clone().json().catch(() => ({}));
    if (error.auth_required) {
      window.location.assign('/login');
      throw new Error('Sessão corporativa expirada');
    }
  }
  return response;
}

function setView(view) {
  for (const name of ['overview','alerts']) {
    const active=name === view;
    $(`${name}-view`).hidden=!active;
    $(`tab-${name}`).setAttribute('aria-selected',String(active));
    $(`tab-${name}`).setAttribute('tabindex',active?'0':'-1');
  }
  if (view === 'overview') renderCharts();
}
function alertAction(server, alert, ignored) {
  function apply(duration) {
    const saved=ignored?ignoredAlerts.restore(server,alert):ignoredAlerts.ignore(server,alert,duration);
    $('alert-storage-note').textContent=saved?'':'Não foi possível salvar a preferência no navegador. Ela vale apenas enquanto esta página estiver aberta.';
    renderAlertCenter();
    const current=alertSnapshots.get(selectedServer);
    if (current) renderInlineAlerts(current);
  }
  const button=make('button','alert-action',ignored?'Reativar aviso':'Ignorar');
  button.type='button';
  button.setAttribute('aria-label',`${ignored?'Reativar':'Ignorar'}: ${alert.message}`);
  if (ignored) {button.addEventListener('click',()=>apply());return button;}
  const control=make('div','ignore-control');
  const options=make('div','ignore-options');options.hidden=true;
  options.setAttribute('role','group');options.setAttribute('aria-label','Por quanto tempo ignorar');
  button.setAttribute('aria-expanded','false');
  for (const [label,duration] of [['24 horas',1],['7 dias',7],['30 dias',30],['Nunca','never']]) {
    const option=make('button','ignore-option',label);option.type='button';
    option.addEventListener('click',()=>apply(duration));options.append(option);
  }
  button.addEventListener('click',()=>{options.hidden=!options.hidden;button.setAttribute('aria-expanded',String(!options.hidden));});
  control.addEventListener('keydown',event=>{if(event.key==='Escape'){options.hidden=true;button.setAttribute('aria-expanded','false');button.focus();}});
  control.addEventListener('focusout',event=>{if(!control.contains(event.relatedTarget)){options.hidden=true;button.setAttribute('aria-expanded','false');}});
  control.append(button,options);return control;
}
function renderInlineAlerts(health) {
  const active=health.alerts.filter(alert=>!ignoredAlerts.expiry(selectedServer,alert));
  $('health-panel').hidden = active.length === 0;
  const ignored=health.alerts.length-active.length;
  const visible = visibleHealth(selectedServer, health);
  $('health-status').textContent = visible.label;
  $('health-status').className = `badge ${visible.state}`;
  const rows=active.map(alert=>{
    const row=make('div',`health-alert ${alert.severity}`);
    row.append(make('span','',alert.message),alertAction(selectedServer,alert,false));
    return row;
  });
  if (ignored) rows.push(make('p','muted',`${ignored} aviso(s) ignorado(s) neste navegador. O status considera apenas os avisos ativos.`));
  replaceContent('health-alerts',rows);
}
function visibleHealth(server, health) {
  const alerts = health.alerts.filter(alert => !ignoredAlerts.expiry(server, alert));
  if (alerts.length === health.alerts.length) return health;
  const state = alerts.some(alert => alert.severity === 'bad') ? 'bad' : alerts.length ? 'warn' : '';
  return {...health, alerts, state, label: state === 'bad' ? 'Crítico' : state ? 'Atenção' : 'Sem alertas'};
}
function renderAlertCenter() {
  const active=[],ignored=[];
  for (const server of servers) {
    const health = alertSnapshots.get(server.id);
    if (health) {
      const visible = visibleHealth(server.id, health);
      updateCardStatus(server.id, visible.label, visible.state);
      const card = serverCards.get(server.id);
      if (card) card.button.title = visible.alerts.map(alert => alert.message).join('\n') || 'Sem alertas ativos';
    }
    for (const alert of alertSnapshots.get(server.id)?.alerts || []) {
      const expiry=ignoredAlerts.expiry(server.id,alert);
      (expiry?ignored:active).push({server,alert,expiry});
    }
  }
  for (const saved of ignoredAlerts.permanent()) {
    const server=servers.find(s=>s.id===saved.server);
    if(server&&!ignored.some(row=>row.server.id===saved.server&&(row.alert.id||row.alert.message)===(saved.alert.id||saved.alert.message))) {
      ignored.push({server,alert:saved.alert,expiry:'never',inactive:true});
    }
  }
  function row({server,alert,expiry,inactive}) {
    const item=make('div',`health-alert alert-center-row ${alert.severity}`);
    const text=make('div','alert-description');
    text.append(make('p','',alert.message));
    if (expiry) text.append(make('small','',expiry==='never'?'Ignorado sem expiração · até reativar manualmente':`Ignorado até ${dateBR.format(new Date(expiry))}`));
    if(inactive) text.append(make('small','','Sem ocorrência atual; a preferência permanece salva.'));
    const actions=make('div','alert-actions');
    actions.append(alertAction(server.id,alert,Boolean(expiry)));item.append(text,actions);
    return item;
  }
  function groupByServer(alerts, emptyMessage) {
    if (!alerts.length) return [make('p', 'muted', emptyMessage)];
    const byServer = new Map();
    for (const entry of alerts) {
      if (!byServer.has(entry.server.id)) byServer.set(entry.server.id, []);
      byServer.get(entry.server.id).push(entry);
    }
    return servers.filter(server => byServer.has(server.id)).map(server => {
      const group = make('section', 'alert-server-group');
      const heading = make('div', 'alert-server-heading');
      const open = make('button', 'alert-action', 'Ver equipamento');
      open.type = 'button';
      open.addEventListener('click', () => serverCards.get(server.id)?.button.click());
      heading.append(make('h3', '', `${server.name} · ${server.ip}`), open);
      const entries = byServer.get(server.id);
      entries.sort((a, b) => Number(b.alert.severity === 'bad') - Number(a.alert.severity === 'bad'));
      group.append(heading, ...entries.map(row));
      return group;
    });
  }
  replaceContent('active-alert-list', groupByServer(active, alertSnapshots.size
    ? 'Nenhum aviso ativo nos equipamentos já consultados.' : 'Aguardando a consulta dos equipamentos...'));
  replaceContent('ignored-alert-list', groupByServer(ignored, 'Nenhum aviso ignorado atualmente.'));
  $('alert-count').textContent=String(active.length);
  $('active-alert-count').textContent=String(active.length);
  $('ignored-alert-count').textContent=String(ignored.length);
}


function formatBytes(value) {
  if (value == null || !Number.isFinite(Number(value))) return '—';
  let num = Number(value);
  // Explicit 1024-based values, with MB included.
  const labels = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let i = 0;
  while (Math.abs(num) >= 1024 && i < labels.length - 1) { num /= 1024; i++; }
  return `${numberBR.format(num)} ${labels[i]}`;
}
function percent(num) { return num == null ? '—' : `${numberBR.format(num)}%`; }
function setBar(id, num) { $(id).style.width = `${Math.max(0, Math.min(100, Number(num) || 0))}%`; }
function formatRate(bytesPerSecond) {
  return bytesPerSecond == null ? '—' : `${numberBR.format((bytesPerSecond * 8) / 1_000_000)} Mbps`;
}
function uptime(seconds) {
  if (seconds == null) return '—';
  const d = Math.floor(seconds / 86400), h = Math.floor((seconds % 86400) / 3600), m = Math.floor((seconds % 3600) / 60);
  return `${d}d ${h}h ${m}min`;
}
function make(tag, className, content) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (content != null) el.textContent = String(content);
  return el;
}
function replaceContent(id, elements) { $(id).replaceChildren(...elements); }
function renderDisks(disks) {
  if (!disks?.length) {
    replaceContent('disk-list', [make('p', 'muted', 'Armazenamento indisponível nesta coleta. Espaço livre não verificado.')]);
    return;
  }
  disks = [...disks].sort((a,b)=>(b.percent ?? -1)-(a.percent ?? -1));
  replaceContent('disk-list', disks.map((d) => {
    const severity = d.percent >= 95 ? 'bad' : d.percent >= 85 ? 'warn' : '';
    const item = make('div', `disk-entry ${severity}`);
    const head = make('div', 'disk-head');
    head.append(make('span', '', d.mountpoint), make('strong', '', `${percent(d.percent)} utilizado`));
    const meta = make('div', 'disk-meta', `${d.device} · ${formatBytes(d.used_bytes)} de ${formatBytes(d.total_bytes)} · ${formatBytes(d.free_bytes)} livres`);
    const bar = make('div', 'bar'); const fill = make('div', 'fill disk-fill');
    fill.style.width = `${Math.max(0, Math.min(100, d.percent || 0))}%`;
    bar.append(fill); item.append(head, meta, bar); return item;
  }));
}
function renderVirtualMachines(data) {
  const selected = servers.find(server => server.id === selectedServer);
  $('virtual-machines-panel').hidden = !data && selected?.type !== 'virtualbox';
  const machines = data?.status === 'ok' ? data.vms || [] : [];
  const running = machines.filter(machine => machine.state === 'running').length;
  $('virtual-machines-count').textContent = machines.length ? `${running}/${machines.length} em execução` : 'Sem dados confirmados';
  $('virtual-machines-message').textContent = !data ? 'Aguardando consulta ao host.'
    : data.status === 'empty' ? 'Nenhuma VM registrada na conta consultada.'
    : data.status !== 'ok' ? 'Não foi possível consultar o VirtualBox. Estados não confirmados.' : '';
  const states = {running:'Ligada',poweroff:'Desligada',saved:'Salva',paused:'Pausada',aborted:'Abortada',
    starting:'Iniciando',stopping:'Desligando',saving:'Salvando',restoring:'Restaurando',unknown:'Estado não confirmado'};
  replaceContent('virtual-machines-list', machines.map(machine => {
    const row = make('div','service-line');
    const state = machine.state === 'running' ? 'ok' : machine.state === 'poweroff' || machine.state === 'saved' ? '' : 'warn';
    row.append(make('span','service-name',machine.name),
      make('span',`service-state ${state}`,states[machine.state] || `Estado: ${machine.state}`));
    return row;
  }));
  $('virtual-machines-checked').textContent = data?.checked_at ? `Última consulta: ${dateBR.format(new Date(data.checked_at * 1000))}` : '';
}
function renderServices(services) {
  const names = {active:'Ativo',inactive:'Parado',failed:'Falha',activating:'Iniciando',deactivating:'Parando',unknown:'Indisponível',missing:'Não encontrado'};
  if (!services?.length) {
    replaceContent('service-list', [make('p', 'muted', 'Estado de serviços não fornecido por este dispositivo.')]);
    return;
  }
  replaceContent('service-list', (services || []).map(s => {
    const item = make('div','service-line');
    const state = make('span',`service-state ${s.status==='active'?'ok':s.status==='failed'?'bad':'warn'}`,names[s.status] || 'Indisponível');
    const controls = make('div', 'service-controls');
    controls.append(state);
    if ((serviceControls[selectedServer] || []).includes(s.id)) {
      const restart = make('button', 'alert-action', 'Reiniciar');
      restart.type = 'button';
      restart.disabled = serviceActionBusy || s.status === 'missing';
      restart.addEventListener('click', () => restartService(s));
      const test = make('button', 'alert-action', 'Testar acesso');
      test.type = 'button';
      test.disabled = serviceActionBusy || s.status === 'missing';
      test.title = 'Verificar comunicação e permissões de gerenciamento do serviço';
      test.addEventListener('click', () => restartService(s, true));
      controls.append(restart, test);
    }
    item.append(make('span','service-name',s.name),controls);
    return item;
  }));
}
async function restartService(service, testOnly = false) {
  if (serviceActionBusy || !(serviceControls[selectedServer] || []).includes(service.id)) return;
  const server = selectedServer;
  const serverName = servers.find(item => item.id === server)?.name || server;
  if (!testOnly && !window.confirm(`Reiniciar "${service.name}" em ${serverName}? O serviço ficará temporariamente indisponível.`)) return;
  serviceActionBusy = true;
  $('service-action-result').textContent = `${testOnly ? 'Testando acesso a' : 'Reiniciando'} ${service.name} em ${serverName}…`;
  refreshOverview(server);
  try {
    const response = await apiRequest('/api/printing/action', {
      method:'POST',
      headers:{'Content-Type':'application/json', 'X-CSRF-Token':$('logout-csrf').value},
      body:JSON.stringify({server, action:testOnly ? 'check_service' : 'restart_service', service:service.id})
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Operação sem confirmação.');
    if (testOnly) {
      if (result.tested !== true) throw new Error('O agente precisa ser atualizado para testar as permissões.');
      if (selectedServer === server) {
        let message = result.permissions_ok
          ? `${service.name}: comunicação e permissões de consultar, iniciar e parar confirmadas. Estado atual: ${result.status}.`
          : `${service.name}: a conta da tarefa API não obteve as permissões necessárias (Windows ${result.windows_error}).`;
        if (result.active_dependents?.length) message += ` Serviços dependentes ativos: ${result.active_dependents.join(', ')}. Eles podem impedir o reinício.`;
        $('service-action-result').textContent = message;
      }
      return;
    }
    if (result.running !== true) throw new Error('Reinício sem confirmação. Confira o servidor antes de repetir.');
    if (selectedServer === server) $('service-action-result').textContent = `${service.name} reiniciado e em execução. O estado será atualizado na próxima consulta.`;
  } catch (error) {
    if (selectedServer === server) $('service-action-result').textContent = error.message;
  } finally {
    serviceActionBusy = false;
    await refreshOverview(server);
  }
}
function renderPrinters(printing) {
  currentPrinting = printing;
  $('printers-panel').hidden = !printing;
  if (!printing) return;
  $('restart-spooler').hidden = selectedServer !== printControlServer;
  $('restart-spooler').disabled = printActionBusy;
  $('refresh-printers').hidden = selectedServer !== printControlServer;
  $('refresh-printers').disabled = printActionBusy;
  $('refresh-printers').textContent = printActionBusy ? 'Aguarde…' : 'Atualizar impressoras';
  const messages = {
    pending: 'Aguardando a primeira consulta das impressoras.',
    error: 'Falha na consulta. Confira PrintManagement, Spooler e as permissões da tarefa no servidor.',
    stale: 'Consulta desatualizada. Confira se o coletor está em execução no servidor.',
  };
  function priority(printer) {
    if (printer.problem_jobs > 0 || /Error|Offline|Paused|PaperOut|PaperJam|NoToner|DoorOpen|UserIntervention/i.test(printer.status || '')) return 0;
    if (printer.stalled_jobs > 0) return 1;
    return printer.jobs > 0 ? 2 : 3;
  }
  const printers = printing.status === 'ok' ? [...(printing.printers || [])].sort((a,b)=>
    priority(a)-priority(b) || a.name.localeCompare(b.name,'pt-BR',{numeric:true,sensitivity:'base'})) : [];
  const visible = printersExpanded ? printers : printers.slice(0,5);
  $('printers-toggle').hidden = printers.length <= 5;
  $('printers-toggle').textContent = printersExpanded ? 'Mostrar somente 5' : `Mostrar todas (${printers.length})`;
  $('printers-toggle').setAttribute('aria-expanded',String(printersExpanded));
  $('printers-message').textContent = messages[printing.status] || (printers.length ? '' : 'Nenhuma impressora foi retornada para a conta do coletor.');
  $('printers-count').textContent = printing.status === 'ok' ? `${printers.length} impressora(s)` : 'Sem dados atuais';
  $('printers-checked').textContent = printing.checked_at ? `Última consulta: ${dateBR.format(new Date(printing.checked_at * 1000))}` : '';
  const states = {Normal:'Normal', Offline:'Offline', Paused:'Pausada', Error:'Erro', PaperOut:'Sem papel', PaperJam:'Papel atolado', Printing:'Imprimindo', Busy:'Ocupada', TonerLow:'Toner baixo', NoToner:'Sem toner', DoorOpen:'Porta aberta', UserIntervention:'Requer intervenção', NotAvailable:'Indisponível', Unknown:'Desconhecido'};
  replaceContent('printers-list', visible.map(printer => {
    const row = make('tr', priority(printer) <= 1 ? 'printer-attention' : '');
    const name = make('td');
    name.append(make('strong', '', printer.name), make('small', '', printer.driver || 'Driver não informado'));
    const address = make('td');
    address.append(make('span', '', printer.address || 'Endereço não informado'), make('small', '', printer.port || 'Porta não informada'));
    const status = make('td');
    const normal = printer.status === 'Normal';
    const translated = (printer.status || 'Unknown').split(',').map(value => states[value.trim()] || value.trim()).join(', ');
    status.append(make('span', `service-state ${normal ? 'ok' : 'warn'}`, translated));
    const jobs = make('td', '', printer.jobs == null ? '—' : printer.jobs);
    if (printer.problem_jobs > 0) jobs.append(make('small', 'warning', `${printer.problem_jobs} trabalho(s) com erro, pausa ou bloqueio`));
    if (printer.stalled_jobs > 0) jobs.append(make('small', 'warning', `${printer.stalled_jobs} trabalho(s) sem progresso reportado há 10 min · possível travamento`));
    if (printer.queue_checked === false) jobs.append(make('small', '', 'Detalhes da fila indisponíveis'));
    row.append(name, address, status, jobs, make('td', '', printer.shared ? printer.share_name || 'Compartilhada' : 'Local'));
    const actions = make('td');
    if (selectedServer === printControlServer) {
      const clear = make('button', 'alert-action', 'Limpar fila');
      clear.type = 'button';
      clear.disabled = printActionBusy;
      clear.addEventListener('click',()=>runPrintAction('clear_queue',printer.name));
      actions.append(clear);
    }
    row.append(actions);
    return row;
  }));
}
async function runPrintAction(action, printer = '') {
  if (printActionBusy || selectedServer !== printControlServer) return;
  const server = selectedServer;
  const message = action === 'clear_queue'
    ? `Limpar todos os trabalhos pendentes da impressora "${printer}"? Os documentos precisarão ser reenviados. As demais filas serão preservadas.`
    : 'Reiniciar o Spooler? Todas as impressoras deste servidor serão interrompidas temporariamente. Isso não limpa automaticamente as filas.';
  if (action !== 'refresh_printers' && !window.confirm(message)) return;
  printActionBusy = true;
  renderPrinters(currentPrinting);
  $('print-action-result').textContent = 'Executando… Aguarde a confirmação.';
  try {
    const response = await apiRequest('/api/printing/action', {
      method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':$('logout-csrf').value},
      body:JSON.stringify({server, action, printer})
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Operação não confirmada');
    if (selectedServer !== server) return;
    if (action === 'refresh_printers') {
      if (!result.printing) throw new Error('O agente precisa ser atualizado para coletar impressoras sob demanda.');
      renderPrinters(result.printing);
      $('print-action-result').textContent = result.printing.status === 'ok'
        ? 'Impressoras atualizadas agora.' : 'A nova coleta falhou. Confira o coletor e as permissões no servidor.';
      return;
    }
    $('print-action-result').textContent = action === 'clear_queue'
      ? `Fila de "${printer}": ${result.removed} trabalho(s) cancelado(s). A lista será atualizada na próxima coleta.`
      : 'Spooler reiniciado e em execução. A lista será atualizada na próxima coleta.';
  } catch (error) {
    if (selectedServer === server) $('print-action-result').textContent = error.message || 'Resultado desconhecido. Confira o servidor antes de tentar novamente.';
  } finally {
    printActionBusy = false;
    renderPrinters(currentPrinting);
  }
}
function renderPg(pg) {
  const badge = $('pg-badge'), listing = [];
  badge.className = 'badge neutral';
  if (pg.status === 'ok') {
    badge.textContent = 'Conectado'; badge.className = 'badge';
    $('pg-total').textContent = formatBytes(pg.total_bytes);
    if (pg.databases?.length) {
      for (const d of pg.databases) {
        const row=make('div','database-line');
        row.append(make('span','name',d.db_name),make('strong','',formatBytes(d.size_bytes)));
        listing.push(row);
      }
    } else listing.push(make('p','muted','Nenhum banco disponível para este usuário de monitoramento.'));
  } else {
    $('pg-total').textContent = '—';
    if (pg.status === 'unconfigured') {
      badge.textContent = 'A configurar';
      listing.push(make('p','muted','A consulta aos bancos será habilitada quando configurarmos um usuário PostgreSQL com permissões de leitura.'));
    } else if (pg.status === 'error') {
      badge.textContent = 'Falha na consulta'; badge.className = 'badge bad';
      listing.push(make('p','muted warning','Não foi possível ler os tamanhos. Verifique a conexão e as permissões.'));
    } else {
      badge.textContent = 'Aguardando';
      listing.push(make('p','muted','Aguardando a primeira verificação do PostgreSQL.'));
    }
  }
  replaceContent('database-list', listing);
  $('pg-checked').textContent = pg.checked_at ? `Última verificação: ${dateBR.format(new Date(pg.checked_at*1000))}` : '';
}
function updateCardStatus(id, text, state = '') {
  const card = serverCards.get(id);
  if (!card) return;
  card.status.textContent = text;
  card.status.className = `badge ${state}`;
  card.dot.classList.toggle('warn', state === 'warn');
  card.dot.classList.toggle('bad', state === 'bad');
}
function selectServer(server) {
  setView('overview');
  window.scrollTo(0, 0);
  if (selectedServer === server.id) return;
  selectedServer = server.id;
  rememberServer();
  $('print-action-result').textContent = '';
  $('service-action-result').textContent = '';
  printersExpanded = false;
  for (const [id, card] of serverCards) {
    card.button.setAttribute('aria-pressed', String(id === selectedServer));
  }
  clearOverview();
  chartData = [];
  serviceMemoryHistory = [];
  historyInterface = null;
  renderCharts();
  $('server-heading').textContent = server.name;
  $('sync-label').textContent = 'Sincronizando...';
  refreshOverview();
  refreshHistory();
}

function toggleServerRotation() {
  if (servers.length < 2) return;
  const button = $('server-rotation');
  if (serverRotation !== null) {
    clearInterval(serverRotation);
    serverRotation = null;
  } else {
    selectServer(servers[0]);
    serverRotation = setInterval(() => {
      const index = servers.findIndex(server => server.id === selectedServer);
      selectServer(servers[(index + 1) % servers.length]);
    }, 15_000);
  }
  const active = serverRotation !== null;
  $('app-shell').classList.toggle('rotation-active', active);
  button.setAttribute('aria-pressed', String(active));
  button.textContent = active ? '⏸' : '▶';
  button.title = active ? 'Parar rotação' : 'Iniciar rotação · 15 segundos por servidor';
}

function renderServerCards() {
  serverCards.clear();
  $('server-cards').replaceChildren(...servers.map(server => {
    const button = make('button', 'server-badge server-card');
    button.type = 'button';
    button.setAttribute('aria-pressed', String(server.id === selectedServer));
    const dot = make('span', 'status-dot warn');
    const identity = make('span', 'server-identity');
    identity.append(make('strong', '', server.name), make('small', '', server.ip));
    if (server.role) identity.append(make('small', '', server.role));
    const status = make('span', 'badge neutral', 'Verificando');
    const collection = make('small', 'collection-state', 'Coleta pendente');
    identity.append(collection);
    button.append(dot, identity, status);
    button.addEventListener('click', () => selectServer(server));
    serverCards.set(server.id, {button, dot, status, collection});
    return button;
  }));
}
function renderOverview(d) {
  $('server-heading').textContent = d.server || 'Visão geral';
  const server = servers.find(item => item.id === selectedServer);
  document.querySelector('.database-panel').hidden = server?.ip !== '192.0.2.40' || d.kind === 'snmp';
  const age = d.collector_last_sample == null ? Infinity : d.now - d.collector_last_sample;
  const recent = age <= 95;
  const health = MonitorHealth.evaluate(d, server);
  $('health-status').textContent = health.label;
  $('health-status').className = `badge ${health.state}`;
  $('sample-age').textContent = d.collector_last_sample == null ? 'Sem amostra disponível.' : `Última amostra: ${dateBR.format(new Date(d.collector_last_sample*1000))} · há ${Math.max(0,Math.floor(age))} s${recent ? '' : ' · desatualizada'}`;
  renderInlineAlerts(health);
  $('cpu-value').textContent = percent(d.cpu_percent);
  $('cpu-sub').textContent = recent ? 'Utilização recente do processador' : 'Sem coleta recente';
  setBar('cpu-bar',d.cpu_percent);
  $('ram-value').textContent = percent(d.ram_percent);
  $('ram-sub').textContent = `${formatBytes(d.ram_used_bytes)} de ${formatBytes(d.ram_total_bytes)}`;
  $('ram-sub').title = d.ram_source || '';
  setBar('ram-bar',d.ram_percent);
  renderDisks(d.disks);
  $('net-value').textContent = formatRate(d.network?.rx_bytes_sec);
  $('net-sub').textContent = d.network?.up == null ? (d.network?.interface || 'Interface indisponível') : d.network.up ? `Download · ${d.network.interface} ativo` : 'Interface desconectada';
  $('rx-value').textContent = formatRate(d.network?.rx_bytes_sec);
  $('tx-value').textContent = formatRate(d.network?.tx_bytes_sec);
  $('net-interface').textContent = `Interface: ${d.network?.interface || '—'}`;
  replaceContent('interface-list', (d.interfaces || []).map(n => {
    const row = make('div', 'service-line');
    const identity = make('span', 'service-name', n.interface);
    identity.append(make('span', `service-state ${n.up == null ? 'warn' : n.up ? 'ok' : 'bad'}`, n.up == null ? 'Sem estado' : n.up ? 'Ativa' : 'Parada'));
    row.append(identity,
      make('span', 'service-state', `↓ ${formatRate(n.rx_bytes_sec)} · ↑ ${formatRate(n.tx_bytes_sec)}`));
    return row;
  }));
  setBar('net-bar',0); // Interface speed is not assumed or fabricated.
  $('uptime-value').textContent = uptime(d.uptime_seconds);
  renderPg(d.postgres);
  renderServices(d.services);
  renderVirtualMachines(d.virtual_machines);
  renderPrinters(d.printing);
  const memory = d.service_memory;
  $('service-memory-panel').hidden = !memory;
  if (memory) {
    const gib = bytes => `${numberBR.format(bytes / 1024**3)} GiB`;
    $('service-memory-current').textContent = memory.private_bytes == null ? 'Sem amostra recente' : gib(memory.private_bytes);
    const limit = memory.limit_bytes ? `Limite: ${gib(memory.limit_bytes)}.` : 'Limite de alerta não configurado.';
    $('service-memory-info').textContent = memory.pid ? `PID ${memory.pid}. ${limit}` : limit;
    renderServiceMemoryChart();
  }
  $('sync-label').textContent = '';
}

function drawLineChart(id, emptyId, values, color, hours, unit = '%') {
  const canvas = $(id), empty = $(emptyId), rect = canvas.getBoundingClientRect();
  if (rect.width < 5) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(rect.width * ratio); canvas.height = Math.round(rect.height * ratio);
  const ctx=canvas.getContext('2d'); ctx.scale(ratio,ratio);
  const w=rect.width,h=rect.height;
  const left=37,right=12,top=12,bottom=27,pw=w-left-right,ph=h-top-bottom;
  ctx.clearRect(0,0,w,h);
  const palette = typeof getComputedStyle === 'function' ? getComputedStyle(document.documentElement) : null;
  ctx.font='10px system-ui, sans-serif';ctx.fillStyle=palette?.getPropertyValue('--chart-text').trim() || '#8497b2';
  ctx.textAlign='right';ctx.textBaseline='middle';
  const maximum = unit === '%' ? 100 : Math.max(1, ...values.map(p=>p.value)) * 1.1;
  [0,.25,.5,.75,1].map(f=>f*maximum).forEach(v=>{
    const y=top+ph*(1-v/maximum);
    ctx.strokeStyle=palette?.getPropertyValue('--chart-grid').trim() || '#2b3c53';ctx.lineWidth=1;ctx.setLineDash([3,5]);ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(w-right,y);ctx.stroke();
    ctx.setLineDash([]);ctx.fillText(unit === '%' ? `${v}%` : numberBR.format(v),left-8,y);
  });
  ctx.textAlign='center';ctx.textBaseline='alphabetic';
  const now=Date.now(), start=now-hours*3600*1000;
  for(let i=0;i<=4;i++){
    const tick=start+(now-start)*i/4;
    const x=left+pw*i/4;
    const label=hours===168?new Date(tick).toLocaleDateString('pt-BR',{day:'2-digit',month:'2-digit'}):new Date(tick).toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit'});
    ctx.fillText(label,x,h-7);
  }
  empty.hidden=values.length>0;
  if(!values.length)return;
  const points=values.map(p=>({x:left+pw*(p.ts*1000-start)/(now-start),y:top+ph*(1-Math.max(0,Math.min(maximum,p.value))/maximum)}));
  ctx.strokeStyle=color;ctx.lineWidth=2.4;ctx.lineJoin='round';ctx.lineCap='round';
  ctx.beginPath();points.forEach((p,i)=>i && values[i].interface === values[i-1].interface && values[i].ts-values[i-1].ts<=Math.max(95,hours*3600/1500*2)?ctx.lineTo(p.x,p.y):ctx.moveTo(p.x,p.y));ctx.stroke();
  if(points.length===1){ctx.fillStyle=color;ctx.beginPath();ctx.arc(points[0].x,points[0].y,3,0,Math.PI*2);ctx.fill();}
}
function renderCharts() {
  const hours=Number($('period').value);
  const cpu=chartData.filter(p=>p.cpu_pct != null).map(p=>({ts:p.ts,value:p.cpu_pct})), ram=chartData.filter(p=>p.ram_pct != null).map(p=>({ts:p.ts,value:p.ram_pct}));
  drawLineChart('cpu-chart','cpu-empty',cpu,'#38bdf8',hours);
  drawLineChart('ram-chart','ram-empty',ram,'#b08aff',hours);
  $('cpu-max').textContent=cpu.length?`Pico: ${percent(Math.max(...cpu.map(p=>p.value)))}`:'Pico: —';
  $('ram-max').textContent=ram.length?`Pico: ${percent(Math.max(...ram.map(p=>p.value)))}`:'Pico: —';
  for (const [direction, field, color] of [['rx','net_rx_bytes_sec','#43d2a0'],['tx','net_tx_bytes_sec','#f5c65f']]) {
    const values=chartData.filter(p=>p[field] != null).map(p=>({ts:p.ts, value:p[field]*8/1_000_000, interface:p.net_interface || historyInterface}));
    drawLineChart(`${direction}-chart`, `${direction}-empty`, values, color, hours, 'Mbps');
    $(`${direction}-max`).textContent=values.length?`Pico: ${numberBR.format(Math.max(...values.map(p=>p.value)))} Mbps`:'Pico: —';
  }
  const names=[...new Set(chartData.map(p=>p.net_interface).filter(Boolean))];
  renderServiceMemoryChart();
  $('history-network-label').textContent=`Tráfego em Mbps · ${names.length ? names.join(', ') : historyInterface || 'interface monitorada'}. Ausências de coleta aparecem como lacunas.`;
}
function renderServiceMemoryChart() {
  if ($('service-memory-panel').hidden) return;
  const values = serviceMemoryHistory.filter(sample => sample.private_bytes != null).map(sample => ({
    ts: sample.ts, value: sample.private_bytes / 1024**3, interface: `${sample.pid}:${sample.started}`,
  }));
  drawLineChart('service-memory-chart', 'service-memory-empty', values, '#b08aff', Number($('period').value), 'GiB');
}
function clearOverview() {
  renderOverview({kind: servers.find(s => s.id === selectedServer)?.type, server: servers.find(s => s.id === selectedServer)?.name || '—',
    ip: '', now: Date.now()/1000, collector_last_sample: null, network: {},
    postgres: {status:'pending'}, disks: [], services: []});
  $('health-panel').hidden = true;
}
async function refreshOverview(server = selectedServer) {
  try {
    const response=await apiRequest(`/api/overview?server=${encodeURIComponent(server)}`);
    if(!response.ok)throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    const recent = data.collector_last_sample != null && data.now - data.collector_last_sample <= 95;
    const health = MonitorHealth.evaluate(data, servers.find(s=>s.id === server));
    alertSnapshots.set(server,health);
    if (recent) ignoredAlerts.reconcile(server,health.alerts);
    renderAlertCenter();
    const card = serverCards.get(server);
    if (card) {
      card.collection.textContent = recent ? 'Coleta ativa' : 'Coleta atrasada';
    }
    if (server !== selectedServer) return;
    renderOverview(data);
  } catch(e) {
    const unavailable={label:'Indisponível',state:'bad',alerts:[{id:'unavailable',severity:'bad',message:'Não foi possível consultar o equipamento; saúde não confirmada.'}]};
    alertSnapshots.set(server,unavailable);
    renderAlertCenter();
    const card = serverCards.get(server);
    if (card) card.collection.textContent = 'Falha na consulta';
    if (server !== selectedServer) return;
    clearOverview();
    if (servers.find(item => item.id === selectedServer)?.type === 'virtualbox') {
      renderVirtualMachines({status:'error',vms:[]});
    }
    $('sync-label').textContent='Sem conexão com o servidor selecionado';
    $('health-status').textContent='Indisponível';
    $('health-status').className='badge bad';
    renderInlineAlerts(unavailable);
    console.error('Não foi possível atualizar o painel:',e);
  }
}
async function refreshHistory() {
  const generation = ++historyRequest;
  try {
    const response=await apiRequest(`/api/history?hours=${encodeURIComponent($('period').value)}&server=${encodeURIComponent(selectedServer)}`);
    if(!response.ok)throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (generation !== historyRequest) return;
    chartData=data.points;
    serviceMemoryHistory = data.service_memory || [];
    historyInterface=data.net_interface || null;
    renderCharts();
  } catch(e) {
    if (generation !== historyRequest) return;
    chartData=[];serviceMemoryHistory=[];renderCharts();console.error('Histórico indisponível:',e);
  }
}
for (const [index, view] of ['overview','alerts'].entries()) {
  $(`tab-${view}`).addEventListener('click',()=>setView(view));
  $(`tab-${view}`).addEventListener('keydown',event=>{
    if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
    event.preventDefault();
    const target=event.key==='Home'?'overview':event.key==='End'?'alerts':['alerts','overview'][index];
    setView(target);$(`tab-${target}`).focus();
  });
}
$('printers-toggle').addEventListener('click',()=>{printersExpanded=!printersExpanded;renderPrinters(currentPrinting);});
$('restart-spooler').addEventListener('click',()=>runPrintAction('restart_spooler'));
$('refresh-printers').addEventListener('click',()=>runPrintAction('refresh_printers'));
$('period').addEventListener('change',refreshHistory);
window.addEventListener('resize',renderCharts);
if (typeof ResizeObserver === 'function') {
  let overviewWidth;
  const chartResizeObserver = new ResizeObserver(([entry]) => {
    const width = entry.contentRect.width;
    if (width > 0 && width !== overviewWidth) {
      overviewWidth = width;
      renderCharts();
    }
  });
  chartResizeObserver.observe($('overview-view'));
}
$('server-rotation').addEventListener('click', toggleServerRotation);

async function initialize() {
  try {
    const authResponse = await apiRequest('/api/auth');
    if (!authResponse.ok) throw new Error('Sessão indisponível');
    const auth = await authResponse.json();
    $('account-menu').hidden = !auth.enabled;
    if (auth.enabled) {
      $('account-name').textContent = auth.user;
      $('logout-csrf').value = auth.csrf;
      const controls = await apiRequest('/api/printing/controls');
      if (controls.ok) {
        const available = await controls.json();
        printControlServer = available.server;
        serviceControls = available.services || {};
      }
    }
    const response = await apiRequest('/api/servers');
    if (!response.ok) throw new Error('Cadastro indisponível');
    const data = await response.json();
    servers = [...data.servers].sort((a,b)=>a.name.localeCompare(b.name,'pt-BR',{numeric:true,sensitivity:'base'}));
    let savedServer;
    try { savedServer = browserStorage?.getItem(selectedServerKey); } catch {}
    selectedServer = servers.find(server=>server.id === savedServer)?.id || servers[0]?.id || 'local';
    if (servers.length) rememberServer();
    renderServerCards();
    $('server-rotation').disabled = servers.length < 2;
    renderAlertCenter();
    servers.forEach(server => refreshOverview(server.id));
    refreshHistory();
  } catch(e) { $('sync-label').textContent='Falha ao carregar cadastro de servidores'; }
}
initialize();
setInterval(()=>{servers.forEach(server => refreshOverview(server.id));refreshHistory();},30_000);
