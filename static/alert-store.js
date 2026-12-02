/* Browser-local notification preferences. Existing numeric expiries remain valid. */
(function(root){
  'use strict';
  function create(storage, now=()=>Date.now()) {
    const storageKey='hnsp-monitor.ignored-alerts.v1';
    let records={};
    try {const value=JSON.parse(storage.getItem(storageKey)||'{}');if(value && typeof value==='object' && !Array.isArray(value))records=value;}catch{}
    const identity=alert=>alert.id||alert.message;
    const key=(server,alert,severity=alert.severity)=>JSON.stringify([server,identity(alert),severity]);
    const save=()=>{try{storage.setItem(storageKey,JSON.stringify(records));return true;}catch{return false;}};
    const until=value=>value && typeof value==='object'?value.until:value;
    function expiry(server,alert){
      if(until(records[key(server,alert,'*')])==='never')return 'never';
      const value=until(records[key(server,alert)]);return Number.isFinite(value)&&value>now()?value:null;
    }
    function remove(server,alert){
      for(const record of Object.keys(records))try{const parts=JSON.parse(record);if(parts[0]===server&&parts[1]===identity(alert))delete records[record];}catch{}
    }
    return {
      expiry,
      ignore(server,alert,duration=1){
        if(![1,7,30,'never'].includes(duration))throw new RangeError('Prazo inválido');
        remove(server,alert);
        records[key(server,alert,duration==='never'?'*':alert.severity)]={until:duration==='never'?'never':now()+duration*24*3600*1000,alert:{...alert},server};
        return save();
      },
      restore(server,alert){remove(server,alert);return save();},
      permanent(){return Object.values(records).filter(value=>value?.until==='never'&&value.alert&&value.server).map(value=>({server:value.server,alert:value.alert}));},
      reconcile(server,alerts){
        const active=new Set(alerts.map(a=>key(server,a)));
        for(const record of Object.keys(records)){
          if(until(records[record])==='never')continue;
          try{if(JSON.parse(record)[0]===server&&!active.has(record))delete records[record];}catch{delete records[record];}
          if(until(records[record])<=now())delete records[record];
        }
        save();
      }
    };
  }
  root.MonitorAlertStore={create};
  if(typeof module!=='undefined')module.exports=root.MonitorAlertStore;
})(typeof globalThis!=='undefined'?globalThis:this);
