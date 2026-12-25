import { useEffect, useState } from 'react';
import { dashboardHeaders } from '../../services/dashboardHeaders';
import { InputField } from '../../components/InputField';

export type Scan = {
  budget: number; cap: number; rows: number; discovered: number; scanned: number; rejected: number;
  health: Record<string,string>; reasons: Record<string,number>;
  candidates: {symbol:string; at:string; score:number; costs:string; volume:number;
    rule:{buy_limit:number;stop:number;target:number}}[];
};

export function fresh(scan?: Scan) {
  return (scan?.candidates ?? []).filter(c => {
    const age = Date.now() - Date.parse(c.at);
    return age >= 0 && age <= 30000;
  });
}

export function Discovery({budget, cap, setCap, scan, update}: {
  budget:number; cap:number; setCap:(v:number)=>void; scan?:Scan; update:(v?:Scan)=>void;
}) {
  const [seconds,setSeconds] = useState(5);
  const [error,setError] = useState('');
  const [,tick] = useState(0);
  useEffect(()=>{
    update(undefined);
    const controller = new AbortController();
    let timer:number;
    const clock = window.setInterval(()=>tick(n=>n+1),1000);
    async function poll(){
      if (!(budget>0 && cap>0 && seconds>=3 && seconds<=300)) return;
      try {
        const response = await fetch('/api/dashboard/discovery',{method:'POST',headers:dashboardHeaders,
          body:JSON.stringify({budget,cap}),signal:AbortSignal.any([controller.signal,AbortSignal.timeout(45000)])});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Discovery unavailable');
        if (!controller.signal.aborted) {update({...data,budget,cap});setError('');}
      } catch(e) {
        if (!controller.signal.aborted) {update(undefined);setError(e instanceof Error?e.message:'Scan failed');}
      } finally {
        if (!controller.signal.aborted) timer=window.setTimeout(poll,seconds*1000);
      }
    }
    void poll();
    return ()=>{controller.abort();clearTimeout(timer);clearInterval(clock);};
  },[budget,cap,seconds,update]);
  const picks=fresh(scan);
  return <fieldset><legend>Automatic NSE discovery · PAPER</legend>
    <div className="setup-grid">
      <InputField label="Price below (₹)" type="number" min="0.01" step="0.01" value={cap||''} onChange={e=>setCap(Number(e.target.value))}/>
      <InputField label="Scan interval (seconds)" type="number" min={3} max={300} value={seconds||''} onChange={e=>setSeconds(Number(e.target.value))}/>
    </div>
    <p>Scans 10 at a time while open. Effective budget ₹{budget}. Saving freezes up to three fresh candidates for external PAPER quotes.</p>
    <p>Suitability only. Entry requires a later pullback to one tick below bid. Stop distance is about 1%, target twice that distance.</p>
    {error && <p role="alert">{error}</p>}
    {scan && <>
      <p>{scan.rows} master rows · {scan.discovered} discovered · {scan.scanned} scanned · {picks.length} eligible · {scan.scanned-picks.length} rejected</p>
      <p>{Object.entries(scan.health).map(([k,v])=>k+' '+v).join(' · ')}</p>
      <p>{Object.entries(scan.reasons).map(([k,v])=>k+' '+v).join(' · ')} · Expired since scan {scan.candidates.length-picks.length}</p>
      <ol>{picks.map(c=><li key={c.symbol}><strong>{c.symbol}</strong> · friction {c.score} bps · fees ₹{c.costs} · volume {c.volume} · limit ₹{c.rule.buy_limit} · stop ₹{c.rule.stop} · target ₹{c.rule.target}</li>)}</ol>
    </>}
    {!picks.length && <p>No trade. No fresh selection available to save. Existing sessions are unchanged.</p>}
  </fieldset>;
}