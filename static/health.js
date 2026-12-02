/* Shared health rules: browser UI and Node regression tests. */
(function (root) {
  'use strict';
  function evaluate(data, config = {}) {
    const alerts = [];
    const add = (severity, message, id) => alerts.push({severity, message, id});
    const age = data.collector_last_sample == null ? Infinity : Math.max(0, data.now - data.collector_last_sample);
    if (age > 95) return {state: 'warn', label: 'Coleta atrasada', alerts: [{id:'collector-stale',severity:'warn', message:'Sem amostra recente do coletor.'}], age};
    if (data.virtual_machines) {
      if (data.virtual_machines.status !== 'ok') add('warn', 'Inventário de máquinas virtuais não confirmado; confira a consulta ao VirtualBox.', 'virtualbox-inventory');
      for (const vm of data.virtual_machines.vms || []) {
        if (vm.state === 'unknown' || vm.state === 'aborted') add('warn', `VM ${vm.name}: ${vm.state === 'aborted' ? 'execução abortada' : 'estado não confirmado'}.`, `virtualbox:${vm.id}`);
      }
    }
    for (const disk of data.disks || []) {
      if (disk.percent >= 95) add('bad', `Disco ${disk.mountpoint}: ${disk.percent}% ocupado.`, `disk:${disk.mountpoint}`);
      else if (disk.percent >= 85) add('warn', `Disco ${disk.mountpoint}: ${disk.percent}% ocupado.`, `disk:${disk.mountpoint}`);
    }
    for (const [key, label] of [['cpu_percent','CPU'], ['ram_percent','RAM']]) {
      if (data[key] >= 95) add('bad', `${label} em ${data[key]}% na amostra atual.`, key);
      else if (data[key] >= 85) add('warn', `${label} em ${data[key]}% na amostra atual.`, key);
      else if (data[key] == null) add('warn', `${label} sem dados.`, `${key}:unknown`);
    }
    for (const service of data.services || []) {
      const required = (config.critical_services || []).includes(service.id || service.name) || service.required;
      if (service.status === 'failed' || (required && ['inactive','missing'].includes(service.status))) add('bad', `Serviço ${service.name}: ${service.status === 'missing' ? 'não encontrado' : 'parado ou com falha'}.`, `service:${service.id || service.name}`);
      else if (required && service.status !== 'active') add('warn', `Serviço ${service.name}: estado não confirmado.`, `service:${service.id || service.name}`);
    }
    for (const id of config.critical_services || []) {
      if (!(data.services || []).some(s => (s.id || s.name) === id)) add('warn', `Serviço essencial ${id}: agente ainda não forneceu o estado.`, `service:${id}`);
    }
    if (data.service_memory?.over_limit === true) {
      const used = (data.service_memory.private_bytes / 1024**3).toFixed(1).replace('.', ',');
      add('bad', `Vivace Backend acima do limite de memória privada (${used} GiB em duas coletas consecutivas).`, 'vivace-memory-high');
    }
    if (data.network?.up == null) add('warn', 'Interface principal sem estado confirmado; verifique a configuração.', 'network-unknown');
    if (data.network?.up === false) add('bad', `Interface principal ${data.network.interface}: desconectada.`, `network:${data.network.interface}`);
    if (!data.disks?.length) add('warn', 'Armazenamento sem dados; espaço livre não verificado.', 'storage-unknown');
    if (data.postgres?.status === 'error') add('warn', 'Falha na consulta do PostgreSQL.', 'postgres-error');
    if (data.postgres?.status === 'ok' && data.postgres.checked_at && data.now-data.postgres.checked_at>660) add('warn', 'Consulta do PostgreSQL desatualizada.', 'postgres-stale');
    const state = alerts.some(a=>a.severity === 'bad') ? 'bad' : alerts.length ? 'warn' : '';
    return {state, label:state === 'bad' ? 'Crítico' : state ? 'Atenção' : 'Sem alertas', alerts, age};
  }
  root.MonitorHealth = {evaluate};
  if (typeof module !== 'undefined') module.exports = root.MonitorHealth;
})(typeof globalThis !== 'undefined' ? globalThis : this);
