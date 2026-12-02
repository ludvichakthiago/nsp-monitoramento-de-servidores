'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
class Element {
  constructor(tag='div'){this.tagName=tag;this.children=[];this.style={};this.attributes={};this.events={};this.textContent='';this.value='24';this.hidden=false;const classes=new Set();this.classList={toggle:(name,on)=>on?classes.add(name):classes.delete(name)};}
  append(...items){this.children.push(...items)}
  replaceChildren(...items){this.children=items}
  setAttribute(k,v){this.attributes[k]=v}
  addEventListener(name,fn){this.events[name]=fn}
  getBoundingClientRect(){return {width:600,height:190}}
  getContext(){return new Proxy({}, {get:(obj,key)=>obj[key] || (()=>{}),set:(obj,key,value)=>(obj[key]=value,true)})}
  click(){this.events.click?.()}
}
const settle=async()=>{for(let i=0;i<6;i++)await new Promise(resolve=>setImmediate(resolve))};
test('dashboard renders critical disk, changes host and clears data when unreachable',async()=>{
  const elements=new Map();
  const html=fs.readFileSync(path.join(__dirname,'../static/index.html'),'utf8');
  for(const match of html.matchAll(/id="([^"]+)"/g))elements.set(match[1],new Element());
  const panel=new Element();
  const now=Math.floor(Date.now()/1000);
  const snapshot={server:'Servidor Exemplo C',ip:'192.0.2.50',now,collector_last_sample:now-10,cpu_percent:10,ram_percent:30,
    disks:[{mountpoint:'C:',percent:16,total_bytes:1000000,used_bytes:160000,free_bytes:840000},{mountpoint:'E:',percent:99,total_bytes:1000000,used_bytes:990000,free_bytes:10000}],
    network:{interface:'Ethernet 50',up:true,rx_bytes_sec:20000000,tx_bytes_sec:10000000},
    interfaces:[{interface:'Ethernet 51',up:false,rx_bytes_sec:0,tx_bytes_sec:0}],
    postgres:{status:'unconfigured'},services:[],uptime_seconds:3600};
  let offline=false;
  const context=vm.createContext({Intl,Date,Math,Number,String,Map,Set,Promise,MonitorHealth:require('../static/health.js'),MonitorAlertStore:require('../static/alert-store.js'),
    document:{getElementById:id=>{assert.ok(elements.has(id),`missing HTML id ${id}`);return elements.get(id)},createElement:tag=>new Element(tag),querySelector:()=>panel},
    window:{devicePixelRatio:1,addEventListener:()=>{},scrollTo:()=>{},localStorage:{getItem:key=>key==='hnsp-monitor.selected-server.v1'?'local':null,setItem:()=>{}}},setInterval:()=>{},console:{error:()=>{}},
    fetch:async url=>({ok:!offline,status:offline?502:200,json:async()=>url==='/api/servers'?{servers:[{id:'local',name:'Servidor Exemplo C',ip:'192.0.2.50'},{id:'fw1',type:'snmp',name:'Firewall 1',ip:'192.0.2.1'}]}:
      url.startsWith('/api/history')?{points:[{ts:now-10,cpu_pct:10,ram_pct:30,net_rx_bytes_sec:20000000,net_tx_bytes_sec:10000000}],net_interface:'Ethernet 50'}:
      {...snapshot,kind:url.includes('fw1')?'snmp':undefined,server:url.includes('fw1')?'Firewall 1':snapshot.server}})});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'),context);
  await settle();
  assert.equal(elements.get('health-status').textContent,'Crítico');
  assert.equal(elements.get('health-panel').hidden,false);
  assert.equal(elements.get('server-heading').textContent,'Servidor Exemplo C');
  assert.equal(panel.hidden,true);
  vm.runInContext("servers.find(item => item.id === 'local').ip = '192.0.2.40'",context);
  await vm.runInContext('refreshOverview()',context);
  assert.equal(panel.hidden,false);
  vm.runInContext("servers.find(item => item.id === 'local').ip = '192.0.2.50'",context);
  await vm.runInContext('refreshOverview()',context);
  assert.equal(panel.hidden,true);
  const busiestDisk=elements.get('disk-list').children[0];
  assert.equal(busiestDisk.children[0].children[0].textContent,'E:');
  assert.match(busiestDisk.children[0].children[1].textContent,/99%/);
  assert.match(busiestDisk.children[1].textContent,/livres/);
  assert.equal(elements.get('server-cards').children.length,2);
  assert.equal(elements.get('server-cards').children[0].children[1].children[0].textContent,'Firewall 1');
  assert.equal(elements.get('rx-empty').hidden,true);
  assert.match(elements.get('rx-max').textContent,/160 Mbps/);
  elements.get('server-cards').children[0].click();await settle();
  assert.equal(panel.hidden,true);
  assert.equal(elements.get('server-cards').children[0].attributes['aria-pressed'],'true');
  elements.get('tab-alerts').click();
  assert.equal(elements.get('overview-view').hidden,true);
  assert.equal(elements.get('alerts-view').hidden,false);
  const before=Number(elements.get('alert-count').textContent);
  const activeGroups=elements.get('active-alert-list').children;
  assert.deepEqual(activeGroups.map(group=>group.children[0].children[0].textContent),
    ['Firewall 1 · 192.0.2.1', 'Servidor Exemplo C · 192.0.2.50']);
  const activeRow=activeGroups[0].children[1];
  const ignoreControl=activeRow.children[1].children[0];
  assert.equal(ignoreControl.children[0].textContent,'Ignorar');
  ignoreControl.children[0].click();
  assert.equal(ignoreControl.children[1].hidden,false);
  assert.deepEqual(ignoreControl.children[1].children.map(option=>option.textContent),['24 horas','7 dias','30 dias','Nunca']);
  ignoreControl.children[1].children[0].click();
  assert.equal(Number(elements.get('alert-count').textContent),before-1);
  assert.equal(elements.get('ignored-alert-count').textContent,'1');
  assert.equal(elements.get('health-status').textContent,'Sem alertas');
  assert.equal(elements.get('health-panel').hidden,true);
  assert.equal(elements.get('server-cards').children[0].children[2].textContent,'Sem alertas');
  await vm.runInContext('refreshOverview()',context);
  assert.equal(elements.get('health-status').textContent,'Sem alertas');
  elements.get('ignored-alert-list').children[0].children[1].children[1].children[0].click();
  assert.equal(elements.get('ignored-alert-count').textContent,'0');
  assert.equal(elements.get('health-status').textContent,'Crítico');
  assert.equal(elements.get('health-panel').hidden,false);
  assert.equal(elements.get('server-cards').children[0].children[2].textContent,'Crítico');
  assert.equal(Number(elements.get('alert-count').textContent),before);
  elements.get('active-alert-list').children[0].children[0].children[1].click();
  assert.equal(elements.get('overview-view').hidden,false);
  context.vmFixture = {status:'ok',checked_at:now,vms:[
    {id:'on',name:'srvGlpi',state:'running'},
    {id:'off',name:'TelefoniaVoIP',state:'poweroff'},
    {id:'uncertain',name:'VM sem resposta',state:'unknown'}
  ]};
  vm.runInContext('renderVirtualMachines(vmFixture)',context);
  assert.equal(elements.get('virtual-machines-panel').hidden,false);
  assert.equal(elements.get('virtual-machines-count').textContent,'1/3 em execução');
  assert.deepEqual(elements.get('virtual-machines-list').children.map(row=>row.children[1].textContent),
    ['Ligada','Desligada','Estado não confirmado']);
  vm.runInContext("renderVirtualMachines({status:'error',vms:[]})",context);
  assert.equal(elements.get('virtual-machines-list').children.length,0);
  assert.match(elements.get('virtual-machines-message').textContent,/Estados não confirmados/);
  vm.runInContext('renderVirtualMachines(null)',context);
  assert.equal(elements.get('virtual-machines-panel').hidden,true);
  vm.runInContext("renderInlineAlerts({label:'Sem alertas',state:'',alerts:[]})",context);
  assert.equal(elements.get('health-panel').hidden,true);
  await vm.runInContext('refreshOverview()',context);
  assert.equal(elements.get('health-panel').hidden,false);
  context.printerFixture={status:'ok',printers:[
    ...['A','B','C','D','E','F'].map(name=>({name,status:'Normal',jobs:0})),
    {name:'Z com erro',status:'Error',jobs:1,problem_jobs:1}
  ]};
  vm.runInContext('renderPrinters(printerFixture)',context);
  assert.equal(elements.get('printers-list').children.length,5);
  assert.equal(elements.get('printers-list').children[0].children[0].children[0].textContent,'Z com erro');
  elements.get('printers-toggle').click();
  assert.equal(elements.get('printers-list').children.length,7);
  vm.runInContext('renderPrinters(printerFixture)',context);
  assert.equal(elements.get('printers-list').children.length,7);
  elements.get('printers-toggle').click();
  assert.equal(elements.get('printers-list').children.length,5);
  const existingFetch = context.fetch;
  let serviceRequest;
  context.window.confirm = () => true;
  context.fetch = async (url, options) => {
    if (url === '/api/printing/action') {
      serviceRequest = JSON.parse(options.body);
      assert.equal(options.method,'POST');
      if (serviceRequest.action === 'check_service') {
        return {ok:true,status:200,json:async()=>({tested:true,permissions_ok:true,status:'Running',active_dependents:[]})};
      }
      return {ok:true,status:200,json:async()=>({running:true})};
    }
    return existingFetch(url, options);
  };
  context.serviceFixture = {id:'4020',name:'4020 - Gerenciador',status:'active'};
  vm.runInContext("serviceControls = {[selectedServer]: ['4020']}; renderServices([serviceFixture]);",context);
  assert.equal(elements.get('service-list').children[0].children[1].children[1].textContent,'Reiniciar');
  await vm.runInContext('restartService(serviceFixture)',context);
  assert.equal(serviceRequest.action,'restart_service');
  assert.equal(serviceRequest.service,'4020');
  assert.equal(serviceRequest.server,'fw1');
  assert.match(elements.get('service-action-result').textContent,/reiniciado e em execução/);
  serviceRequest = undefined;
  context.window.confirm = () => false;
  await vm.runInContext('restartService(serviceFixture)',context);
  assert.equal(serviceRequest,undefined);
  await vm.runInContext('restartService(serviceFixture, true)',context);
  assert.equal(serviceRequest.action,'check_service');
  assert.equal(serviceRequest.service,'4020');
  assert.match(elements.get('service-action-result').textContent,/permissões de consultar, iniciar e parar confirmadas/);
  offline=true;
  await vm.runInContext('refreshOverview()',context);
  assert.equal(elements.get('health-status').textContent,'Indisponível');
  assert.equal(elements.get('health-panel').hidden,false);
  assert.match(elements.get('disk-list').children[0].textContent,/Armazenamento indisponível/);
});

test('selection defaults to first sorted server and survives reload with fallback for removed servers',async()=>{
  const saved=new Map();
  const storage={getItem:key=>saved.get(key)||null,setItem:(key,value)=>saved.set(key,value)};
  async function load(storageOverride=storage){
    const timers = new Map();
    const elements=new Map();
    const html=fs.readFileSync(path.join(__dirname,'../static/index.html'),'utf8');
    for(const match of html.matchAll(/id="([^"]+)"/g))elements.set(match[1],new Element());
    const context=vm.createContext({Intl,Date,Math,Number,String,Map,Set,Promise,
      MonitorHealth:require('../static/health.js'),MonitorAlertStore:require('../static/alert-store.js'),
      document:{getElementById:id=>elements.get(id),createElement:tag=>new Element(tag),querySelector:()=>new Element()},
      window:{localStorage:storageOverride,devicePixelRatio:1,addEventListener:()=>{},scrollTo:()=>{}},
      setInterval:(callback, delay)=>{timers.set(delay,callback);return delay;},
      clearInterval:id=>timers.delete(id),
      fetch:async url=>({ok:url==='/api/auth'||url==='/api/servers',status:200,json:async()=>url==='/api/auth'?{enabled:false}:
        {servers:[{id:'local',name:'Servidor Exemplo B'},{id:'node-dc',name:'Servidor Exemplo A'},{id:'fw1',name:'Firewall 1'}]}})});
    vm.runInContext(fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8'),context);
    await settle();
    return {elements,timers,selected:()=>vm.runInContext('selectedServer',context)};
  }
  let page=await load();
  assert.equal(page.selected(),'fw1');
  assert.equal(page.elements.get('server-cards').children[0].attributes['aria-pressed'],'true');
  page.elements.get('server-cards').children[1].click();
  assert.equal(page.selected(),'node-dc');
  assert.equal(saved.get('hnsp-monitor.selected-server.v1'),'node-dc');
  page=await load();
  assert.equal(page.selected(),'node-dc');
  saved.set('hnsp-monitor.selected-server.v1','removed-server');
  page=await load();
  assert.equal(page.selected(),'fw1');
  assert.equal(saved.get('hnsp-monitor.selected-server.v1'),'fw1');
  page=await load({getItem:()=>{throw Error('denied')},setItem:()=>{throw Error('denied')}});
  assert.equal(page.selected(),'fw1');
  page.elements.get('server-cards').children[2].click();
  const rotation = page.elements.get('server-rotation');
  rotation.click();
  assert.equal(page.selected(),'fw1');
  assert.equal(rotation.attributes['aria-pressed'],'true');
  for (const expected of ['node-dc','local','fw1']) {
    page.timers.get(15_000)();
    assert.equal(page.selected(),expected);
  }
  rotation.click();
  assert.equal(rotation.attributes['aria-pressed'],'false');
  assert.equal(page.timers.has(15_000),false);
  assert.equal(page.timers.has(30_000),true);
});
