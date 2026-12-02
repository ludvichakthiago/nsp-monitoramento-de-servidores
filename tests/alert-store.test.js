'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {create}=require('../static/alert-store.js');
const {evaluate}=require('../static/health.js');
function fixture(){const values=new Map();let clock=1000;const storage={getItem:k=>values.get(k)||null,setItem:(k,v)=>values.set(k,v)};return {storage,store:create(storage,()=>clock),tick:ms=>clock+=ms};}
const alert={id:'disk:E:',severity:'warn',message:'Disco E: 90%'};
test('ignoring persists on reload and is scoped to server',()=>{
 const f=fixture();assert.equal(f.store.ignore('node-dc',alert),true);
 assert.ok(create(f.storage,()=>1000).expiry('node-dc',alert));assert.equal(f.store.expiry('node-agent',alert),null);
});
test('percentage changes keep same acknowledgement; escalation reappears',()=>{
 const f=fixture();f.store.ignore('node-dc',alert);
 assert.ok(f.store.expiry('node-dc',{...alert,message:'Disco E: 91%'}));
 assert.equal(f.store.expiry('node-dc',{...alert,severity:'bad'}),null);
});
test('ignored warning expires after 24 hours',()=>{
 const f=fixture();f.store.ignore('node-dc',alert);f.tick(24*3600*1000);assert.equal(f.store.expiry('node-dc',alert),null);
});
test('resolved incident returning is no longer ignored',()=>{
 const f=fixture();f.store.ignore('node-dc',alert);f.store.reconcile('node-dc',[]);assert.equal(f.store.expiry('node-dc',alert),null);
});
test('restore removes acknowledgement',()=>{
 const f=fixture();f.store.ignore('node-dc',alert);f.store.restore('node-dc',alert);assert.equal(f.store.expiry('node-dc',alert),null);
});
test('storage denial keeps in-memory behavior without crashing',()=>{
 const store=create({getItem:()=>{throw Error('denied')},setItem:()=>{throw Error('denied')}});
 assert.equal(store.ignore('node-dc',alert),false);assert.ok(store.expiry('node-dc',alert));
});
test('stable health identifiers distinguish unavailable CPU from high CPU',()=>{
 const data={now:1000,collector_last_sample:999,cpu_percent:85,ram_percent:40,network:{up:true},disks:[{mountpoint:'E:',percent:90}]};
 const high=evaluate(data).alerts.find(a=>a.id==='cpu_percent');
 const missing=evaluate({...data,cpu_percent:null}).alerts.find(a=>a.id==='cpu_percent:unknown');
 assert.ok(high);assert.ok(missing);assert.notEqual(high.id,missing.id);
});

test('7 and 30 day snoozes expire at the selected deadline',()=>{
 for(const days of [7,30]){const f=fixture();f.store.ignore('node-dc',alert,days);f.tick(days*24*3600*1000-1);assert.ok(f.store.expiry('node-dc',alert));f.tick(1);assert.equal(f.store.expiry('node-dc',alert),null);}
});
test('never survives recovery, escalation, reload and time passage until restored',()=>{
 const f=fixture();f.store.ignore('node-dc',alert,'never');f.store.reconcile('node-dc',[]);f.tick(400*24*3600*1000);
 const reloaded=create(f.storage,()=>Date.now());assert.equal(reloaded.expiry('node-dc',{...alert,severity:'bad'}),'never');
 assert.equal(reloaded.permanent().length,1);reloaded.restore('node-dc',{...alert,severity:'bad'});assert.equal(reloaded.expiry('node-dc',alert),null);
});
test('legacy numeric expiry is retained',()=>{
 const values=new Map([['hnsp-monitor.ignored-alerts.v1',JSON.stringify({[JSON.stringify(['node-dc',alert.id,alert.severity])]:9000})]]);
 const store=create({getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)},()=>1000);
 assert.equal(store.expiry('node-dc',alert),9000);
});
test('unsupported duration does not silently create a preference',()=>{
 const f=fixture();assert.throws(()=>f.store.ignore('node-dc',alert,3),RangeError);assert.equal(f.store.expiry('node-dc',alert),null);
});
