'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {evaluate} = require('../static/health.js');
const base = () => ({now:1000,collector_last_sample:990,cpu_percent:20,ram_percent:40,
  disks:[{mountpoint:'C:',percent:50}], network:{up:true,interface:'Ethernet'},services:[],postgres:{status:'unconfigured'}});

test('VirtualBox poweroff is visible without an implicit failure and unknown state warns',()=>{
  const d=base();
  d.virtual_machines={status:'ok',vms:[{id:'vm1',name:'VM',state:'poweroff'}]};
  assert.equal(evaluate(d).state,'');
  d.virtual_machines.vms[0].state='unknown';
  assert.equal(evaluate(d).state,'warn');
  assert.equal(evaluate(d).alerts[0].id,'virtualbox:vm1');
  d.virtual_machines={status:'error',vms:[]};
  assert.equal(evaluate(d).state,'warn');
});
test('recent collection is distinct from critical disk health',()=>{
  const d=base();d.disks.push({mountpoint:'E:',percent:100});
  const h=evaluate(d);assert.equal(h.state,'bad');assert.ok(h.alerts.some(a=>a.message.includes('E:')));assert.equal(h.age,10);
});
test('85 and 95 percent boundaries',()=>{
  const d=base();d.disks[0].percent=85;assert.equal(evaluate(d).state,'warn');
  d.disks[0].percent=95;assert.equal(evaluate(d).state,'bad');
});
test('unknown metrics are not zero or healthy',()=>{
  const d=base();d.cpu_percent=null;d.disks=[];assert.equal(evaluate(d).state,'warn');
});
test('required DNS down is critical; optional stopped service is not',()=>{
  const d=base();d.services=[{id:'DNS',name:'DNS',status:'inactive'}];
  assert.equal(evaluate(d).state,'');assert.equal(evaluate(d,{critical_services:['DNS']}).state,'bad');
});
test('old agent missing AD data is unknown, not proven down',()=>{
  const h=evaluate(base(),{critical_services:['NTDS']});assert.equal(h.state,'warn');assert.match(h.alerts[0].message,/não forneceu/);
});
test('stale data is not presented as current health',()=>{
  const d=base();d.collector_last_sample=800;d.disks[0].percent=100;
  assert.equal(evaluate(d).label,'Coleta atrasada');
});
test('unselected down interfaces do not trigger false link failure',()=>{
  const d=base();d.interfaces=[{interface:'lo0',up:false}];assert.equal(evaluate(d).state,'');
  d.network.up=false;assert.equal(evaluate(d).state,'bad');
});
test('PostgreSQL query failure and stale checks warn',()=>{
  const d=base();d.postgres={status:'error'};assert.equal(evaluate(d).state,'warn');
  d.postgres={status:'ok',checked_at:100};assert.equal(evaluate(d).state,'warn');
});
