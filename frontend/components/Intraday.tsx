"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type Outlook = { decision:string; reason:string; symbol:string; as_of:string; until:string; direction:string; price_range:{low:number|null;high:number|null} };
const clock = (iso:string) => new Date(iso).toLocaleTimeString("en-US",{timeZone:"America/New_York",hour:"numeric",minute:"2-digit"});

export function Intraday({symbols}:{symbols:string[]}) {
  const [symbol,setSymbol]=useState(symbols[0] || "");
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const [result,setResult]=useState<Outlook|null>(null);
  useEffect(()=>{
    if (!result) return;
    const expire=()=>{setResult(null);setMessage("No trade — A new bar is due. Refresh the outlook.")};
    const id=setTimeout(expire,Math.max(0,Date.parse(result.as_of)+300000-Date.now()));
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
  </section>;
}
