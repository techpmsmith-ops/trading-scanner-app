"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type Outlook = { minute?:string; minute_end?:string; last?:number; target?:number; decision:string; reason:string; symbol:string; as_of:string; until:string; direction:string; price_range:{low:number|null;high:number|null} };
const clock = (iso:string) => new Date(iso).toLocaleTimeString("en-US",{timeZone:"America/New_York",hour:"numeric",minute:"2-digit"});

export function Intraday({symbols}:{symbols:string[]}) {
  const [symbol,setSymbol]=useState(symbols[0] || "");
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const [result,setResult]=useState<Outlook|null>(null);
  useEffect(()=>{
    if (!result) return;
    const expire=()=>{setResult(null);setMessage("No trade — A new bar is due. Refresh the outlook.")};
    const id=setTimeout(expire,Math.max(0,Math.min(Date.parse(result.as_of)+300000,result.minute_end?Date.parse(result.minute_end)+60000:Infinity)-Date.now()));
    return ()=>clearTimeout(id);
  },[result]);
  async function run(){
    setResult(null); setBusy(true); setMessage("");
    try {
      setResult(await api<Outlook>("/api/kronos/intraday/"+encodeURIComponent(symbol),{method:"POST"}));
    } catch(e) {
      let detail="Forecast unavailable. Check the feed and session.";
      try {const info=JSON.parse((e as Error).message); if(typeof info.detail==="string") detail=info.detail;} catch {}
      setMessage("No trade — "+detail);
    } finally {setBusy(false);}
  }
  return <section className="rounded-md border border-border bg-panel p-4">
    <h2 className="font-semibold">Intraday Kronos · 15-minute outlook</h2>
    <p className="my-2 text-sm text-muted">Research only · Completed 5-minute bars from Yahoo Finance · Regular US session · Data may be delayed</p>
    <div className="flex flex-wrap items-center gap-3">
      <select aria-label="Focus symbol" className="rounded border border-border bg-panel p-2" disabled={busy} value={symbol} onChange={e=>{setSymbol(e.target.value);setResult(null);setMessage("")}}>
        {symbols.map(s=><option key={s}>{s}</option>)}
      </select>
      <button disabled={!symbol||busy} onClick={run} className="rounded bg-positive px-3 py-2 text-sm font-semibold text-black">{busy?"Checking bars…":"Run outlook"}</button>
      <span role="status" className="text-sm">{message}{result && <><strong>{result.decision} — {result.reason}</strong><br />{result.symbol} · {clock(result.as_of)} – {clock(result.until)} ET · {result.direction} {result.price_range.low!=null && result.price_range.high!=null && <>· ${result.price_range.low.toFixed(2)} – ${result.price_range.high.toFixed(2)}</>}</>}</span>
    </div>
    {result?.minute_end && <p className="mt-2 text-sm">Completed minute ending {clock(result.minute_end)} ET · {result.minute} · Close ${result.last?.toFixed(2)}</p>}
    <CostEstimate key={symbol} result={result}/>
  </section>;
}

function CostEstimate({result}:{result:Outlook|null}) {
  const labels=["Shares","Spread ($ per share)","Slippage ($ per share, each way)","Total fees ($, both ways)"];
  const [inputs,edit]=useState(["","","",""]);
  const [qty,spread,slip,fees]=inputs.map(Number);
  const valid=inputs.every(x=>x.trim()!=="" && Number.isFinite(+x) && +x>=0) && Number.isSafeInteger(qty) && qty>0;
  const cost=(spread+2*slip)*qty+fees;
  const move=result?.last && result.target && ["bullish","bearish"].includes(result.direction)
      ? (result.target-result.last)*(result.direction==="bullish"?1:-1)*qty : null;
  return <div className="mt-4 border-t border-border pt-3 text-sm">
    <h3 className="font-semibold">Stock round-trip estimate · Manual inputs</h3>
    <p className="my-2 text-muted">Assumes an unchanged spread and equal slippage each way. Excludes borrow costs and options. No live quote verification.</p>
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{labels.map((label,i)=>
      <label key={label}>{label}<input className="mt-1 block w-full rounded border border-border bg-panel p-2" type="number" min={i===0?1:0} step={i===0?1:"any"} value={inputs[i]} onChange={e=>edit(inputs.map((v,j)=>j===i?e.target.value:v))}/></label>)}</div>
    <p className="mt-3" role="status">{valid ? <>Estimated cost ${cost.toFixed(2)} · Break-even move ${(cost/qty).toFixed(4)} per share
    {move!==null && <> · Modeled move after costs ${(move-cost).toFixed(2)} {move<=cost && "· No trade — costs absorb the move"}</>}</> : "Enter all four values to estimate costs. Use zero only for known zero costs."}</p>
  </div>;
}
