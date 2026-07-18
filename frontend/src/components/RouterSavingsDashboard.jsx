import React, { useState, useEffect, useCallback, useRef } from "react";
import { useAuth } from "../contexts/AuthContext";
import axios from "axios";
import { API_BASE_URL } from "../config";
import {
  AreaChart, Area, PieChart, Pie, Cell, ResponsiveContainer,
  XAxis, YAxis, CartesianGrid, Tooltip, Legend
} from "recharts";
import {
  TrendingDown, RefreshCw, Activity, Layers, Cpu
} from "lucide-react";

/* provider metadata */
const PROVIDER_META = {
  groq:    { label: "Groq",   color: "#f97316", icon: "⚡" },
  gemini:  { label: "Gemini", color: "#06b6d4", icon: "✦" },
  claude:  { label: "Claude", color: "#a78bfa", icon: "◆" },
  openai:  { label: "GPT-4",  color: "#10b981", icon: "●" },
  ollama:  { label: "Ollama", color: "#64748b", icon: "○" },
  minimax: { label: "MiniMax",color: "#ec4899", icon: "★" },
  unknown: { label: "Other",  color: "#475569", icon: "·" },
};
const TIER_COLORS = { Cheap:"#10b981", Mid:"#6366f1", High:"#f59e0b", Cache:"#06b6d4" };

/* animated counter hook */
function useAnimatedValue(target, duration=900) {
  const [val, setVal] = useState(0);
  const raf = useRef(null);
  useEffect(() => {
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now-start)/duration);
      const ease = t<0.5?2*t*t:-1+(4-2*t)*t;
      setVal(target * ease);
      if (t<1) raf.current = requestAnimationFrame(step);
    };
    raf.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf.current);
  }, [target, duration]);
  return val;
}

/* KPI card */
function KpiCard({ label, value, sub, prefix="", suffix="", color, pulse }) {
  const animated = useAnimatedValue(typeof value==="number"?value:0);
  const display = typeof value==="number"
    ? `${prefix}${animated.toLocaleString("en-US",{maximumFractionDigits:2})}${suffix}`
    : value;
  return (
    <div style={{
      background:"linear-gradient(135deg,rgba(13,17,32,0.9) 0%,rgba(17,24,39,0.9) 100%)",
      border:`1px solid ${color}30`,boxShadow:`0 0 24px ${color}20,inset 0 1px 0 rgba(255,255,255,0.05)`,
      borderRadius:16,padding:"1.5rem",position:"relative",overflow:"hidden",
      transition:"transform 0.2s",cursor:"default",
    }}
      onMouseEnter={e=>e.currentTarget.style.transform="translateY(-2px)"}
      onMouseLeave={e=>e.currentTarget.style.transform="translateY(0)"}
    >
      {pulse&&<span style={{position:"absolute",top:14,right:14,width:8,height:8,borderRadius:"50%",
        background:color,boxShadow:`0 0 8px ${color}`,animation:"rsd-pulse 1.8s ease-in-out infinite"}}/>}
      <div style={{position:"absolute",top:-20,right:-20,width:80,height:80,
        borderRadius:"50%",background:`${color}15`,filter:"blur(20px)"}}/>
      <p style={{fontSize:11,fontWeight:600,letterSpacing:"0.08em",textTransform:"uppercase",
        color:"#64748b",marginBottom:8}}>{label}</p>
      <p style={{fontSize:32,fontWeight:900,color,lineHeight:1,fontVariantNumeric:"tabular-nums",
        marginBottom:6}}>{display}</p>
      {sub&&<p style={{fontSize:12,color:"#475569",marginTop:4}}>{sub}</p>}
    </div>
  );
}

/* provider bar */
function ProviderBar({ name, pct, requests, color, icon }) {
  return (
    <div style={{marginBottom:14}}>
      <div style={{display:"flex",justifyContent:"space-between",alignItems:"center",marginBottom:6}}>
        <span style={{display:"flex",alignItems:"center",gap:8,fontSize:13,fontWeight:600,color:"#cbd5e1"}}>
          <span style={{fontSize:16}}>{icon}</span>{name}
        </span>
        <span style={{fontSize:13,fontWeight:700,color,fontVariantNumeric:"tabular-nums"}}>
          {pct.toFixed(1)}%
          <span style={{fontSize:11,color:"#475569",marginLeft:6}}>{requests.toLocaleString()} req</span>
        </span>
      </div>
      <div style={{height:6,background:"rgba(255,255,255,0.05)",borderRadius:999,overflow:"hidden"}}>
        <div style={{height:"100%",borderRadius:999,width:`${Math.min(100,pct)}%`,
          background:`linear-gradient(90deg,${color}aa,${color})`,boxShadow:`0 0 10px ${color}60`,
          transition:"width 1.2s cubic-bezier(0.34,1.56,0.64,1)"}}/>
      </div>
    </div>
  );
}

/* dark tooltip */
const DarkTooltip = ({ active, payload, label }) => {
  if (!active||!payload?.length) return null;
  return (
    <div style={{background:"rgba(13,17,32,0.97)",border:"1px solid rgba(255,255,255,0.1)",
      borderRadius:10,padding:"10px 14px",fontSize:12,color:"#e2e8f0",
      boxShadow:"0 8px 32px rgba(0,0,0,0.5)"}}>
      <p style={{fontWeight:700,marginBottom:6,color:"#94a3b8"}}>{label}</p>
      {payload.map((p,i)=>(
        <div key={i} style={{display:"flex",alignItems:"center",gap:6,marginBottom:3}}>
          <span style={{width:8,height:8,borderRadius:"50%",background:p.color,flexShrink:0}}/>
          <span style={{color:"#94a3b8"}}>{p.name}:</span>
          <span style={{fontWeight:700,color:p.color}}>
            ${typeof p.value==="number"?p.value.toFixed(4):p.value}
          </span>
        </div>
      ))}
    </div>
  );
};

/* demo data */
function demoData() {
  const trend = Array.from({length:30},(_,i)=>{
    const d=new Date(); d.setDate(d.getDate()-(29-i));
    return {
      date: d.toLocaleDateString("en-US",{month:"short",day:"numeric"}),
      baseline: +(6.1+Math.random()*2).toFixed(4),
      actual:   +(2.06+Math.random()*0.5).toFixed(4),
    };
  });
  return {
    total_requests:12456, baseline_cost_usd:183.22, actual_cost_usd:61.81,
    saved_usd:121.41, saved_pct:66.3, avg_latency_ms:1240, cache_hit_rate:0.38,
    period_days:30,
    provider_breakdown:[
      {provider:"groq",  pct:58,requests:7224,avg_cost_usd:0.0003},
      {provider:"gemini",pct:22,requests:2740,avg_cost_usd:0.0008},
      {provider:"claude",pct:10,requests:1246,avg_cost_usd:0.0021},
      {provider:"openai",pct:8, requests:996, avg_cost_usd:0.0041},
      {provider:"ollama",pct:2, requests:249, avg_cost_usd:0.0},
    ],
    tier_distribution:{Cheap:58,Mid:28,High:10,Cache:4},
    daily_trend:trend,
  };
}

export default function RouterSavingsDashboard() {
  const { getAuthHeaders } = useAuth();
  const [data, setData]       = useState(null);
  const [loading, setLoading] = useState(true);
  const [isDemo, setIsDemo]   = useState(false);
  const [days, setDays]       = useState(30);
  const [lastRefresh, setLast]= useState(null);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await axios.get(`${API_BASE_URL}/analytics/router-savings?days=${days}`,
        { headers: getAuthHeaders() });
      setData(res.data); setIsDemo(false);
    } catch {
      setData(demoData()); setIsDemo(true);
    } finally {
      setLoading(false); setLast(new Date());
    }
  }, [days, getAuthHeaders]);

  useEffect(() => { fetchData(); }, [fetchData]);
  useEffect(() => { const id=setInterval(fetchData,60000); return ()=>clearInterval(id); }, [fetchData]);

  if (loading) return (
    <div style={{display:"flex",alignItems:"center",justifyContent:"center",height:300,gap:12}}>
      <div style={{width:28,height:28,border:"3px solid rgba(99,102,241,0.2)",borderTopColor:"#6366f1",
        borderRadius:"50%",animation:"rsd-spin 0.8s linear infinite"}}/>
      <span style={{fontSize:14,color:"#64748b"}}>Loading router analytics…</span>
    </div>
  );

  const d = data;
  const savedPct = d.saved_pct ?? (d.saved_usd/(d.baseline_cost_usd||1)*100);
  const tierData = Object.entries(d.tier_distribution||{}).map(([k,v])=>({name:k,value:v}));

  return (
    <div style={{fontFamily:"Inter,system-ui,sans-serif"}}>
      <style>{`
        @keyframes rsd-spin  { to{transform:rotate(360deg)} }
        @keyframes rsd-pulse { 0%,100%{opacity:1;transform:scale(1)} 50%{opacity:.4;transform:scale(1.4)} }
        @keyframes rsd-fadein{ from{opacity:0;transform:translateY(8px)} to{opacity:1;transform:none} }
        .rsd-card { animation:rsd-fadein 0.4s ease both; }
      `}</style>

      {/* header */}
      <div style={{display:"flex",alignItems:"flex-start",justifyContent:"space-between",
        marginBottom:28,flexWrap:"wrap",gap:12}}>
        <div>
          <h2 style={{fontSize:22,fontWeight:800,color:"#f1f5f9",margin:0,
            display:"flex",alignItems:"center",gap:10}}>
            <span style={{background:"linear-gradient(135deg,#6366f1,#06b6d4)",
              WebkitBackgroundClip:"text",WebkitTextFillColor:"transparent"}}>
              AI Router Analytics
            </span>
            {isDemo&&<span style={{fontSize:11,background:"rgba(99,102,241,0.15)",
              border:"1px solid rgba(99,102,241,0.3)",borderRadius:20,padding:"2px 10px",
              color:"#818cf8",fontWeight:600}}>DEMO</span>}
          </h2>
          <p style={{fontSize:13,color:"#475569",margin:"4px 0 0"}}>
            Exactly what PromptPilot saves you — in real dollars.
          </p>
        </div>
        <div style={{display:"flex",alignItems:"center",gap:8}}>
          {[7,30,90].map(n=>(
            <button key={n} onClick={()=>setDays(n)} style={{
              padding:"6px 14px",borderRadius:8,fontSize:12,fontWeight:600,cursor:"pointer",
              border:days===n?"1px solid #6366f1":"1px solid rgba(255,255,255,0.08)",
              background:days===n?"rgba(99,102,241,0.2)":"rgba(255,255,255,0.03)",
              color:days===n?"#818cf8":"#475569",transition:"all 0.15s",
            }}>{n}d</button>
          ))}
          <button onClick={fetchData} style={{padding:"6px 12px",borderRadius:8,fontSize:12,
            fontWeight:600,border:"1px solid rgba(255,255,255,0.08)",cursor:"pointer",
            background:"rgba(255,255,255,0.03)",color:"#475569",
            display:"flex",alignItems:"center",gap:5}}>
            <RefreshCw size={13}/> Refresh
          </button>
        </div>
      </div>

      {/* 5 KPI cards */}
      <div className="rsd-card" style={{display:"grid",
        gridTemplateColumns:"repeat(auto-fit,minmax(180px,1fr))",gap:16,marginBottom:28}}>
        <KpiCard label="Requests"      value={d.total_requests}    sub={`Last ${d.period_days} days`}                   color="#6366f1" pulse/>
        <KpiCard label="Cost Without PromptPilot" prefix="$" value={d.baseline_cost_usd} sub="If always using GPT-4"  color="#f43f5e"/>
        <KpiCard label="Actual Cost"   prefix="$" value={d.actual_cost_usd}  sub="After routing + cache"              color="#10b981" pulse/>
        <KpiCard label="Saved"         prefix="$" value={d.saved_usd} sub={`${savedPct.toFixed(0)}% reduction`}       color="#f59e0b" pulse/>
        <KpiCard label="Avg Latency"   value={d.avg_latency_ms/1000} suffix=" s" sub="p50 end-to-end"                 color="#06b6d4"/>
      </div>

      {/* savings banner */}
      <div className="rsd-card" style={{
        background:"linear-gradient(135deg,rgba(16,185,129,0.12) 0%,rgba(6,182,212,0.08) 100%)",
        border:"1px solid rgba(16,185,129,0.25)",borderRadius:14,padding:"18px 24px",
        marginBottom:28,display:"flex",alignItems:"center",
        justifyContent:"space-between",flexWrap:"wrap",gap:12,
        boxShadow:"0 0 40px rgba(16,185,129,0.08)",
      }}>
        <div style={{display:"flex",alignItems:"center",gap:14}}>
          <div style={{width:48,height:48,borderRadius:12,flexShrink:0,
            background:"rgba(16,185,129,0.15)",border:"1px solid rgba(16,185,129,0.3)",
            display:"flex",alignItems:"center",justifyContent:"center"}}>
            <TrendingDown size={22} color="#10b981"/>
          </div>
          <div>
            <p style={{fontSize:16,fontWeight:800,color:"#10b981",margin:0}}>
              You saved <span style={{fontSize:24}}>${d.saved_usd.toFixed(2)}</span> in {d.period_days} days
            </p>
            <p style={{fontSize:12,color:"#475569",margin:"2px 0 0"}}>
              Smart routing cut your LLM bill by {savedPct.toFixed(0)}% vs always using a frontier model.
            </p>
          </div>
        </div>
        <div style={{display:"flex",gap:24}}>
          {[
            {label:"Cache Hit Rate",value:`${((d.cache_hit_rate||0)*100).toFixed(1)}%`,color:"#06b6d4"},
            {label:"Cheap Tier",    value:`${(d.tier_distribution?.Cheap||0).toFixed(0)}%`,color:"#10b981"},
          ].map(it=>(
            <div key={it.label} style={{textAlign:"center"}}>
              <p style={{fontSize:20,fontWeight:800,color:it.color,margin:0}}>{it.value}</p>
              <p style={{fontSize:11,color:"#475569",margin:0}}>{it.label}</p>
            </div>
          ))}
        </div>
      </div>

      {/* 2-col: provider bars + routing donut */}
      <div style={{display:"grid",gridTemplateColumns:"1fr 1fr",gap:20,marginBottom:20}}>
        {/* provider breakdown */}
        <div className="rsd-card" style={{background:"rgba(13,17,32,0.8)",
          border:"1px solid rgba(255,255,255,0.06)",borderRadius:16,padding:"1.5rem",
          boxShadow:"0 4px 24px rgba(0,0,0,0.3)"}}>
          <div style={{display:"flex",alignItems:"center",gap:8,marginBottom:20}}>
            <Layers size={16} color="#6366f1"/>
            <h3 style={{fontSize:14,fontWeight:700,color:"#e2e8f0",margin:0}}>Provider Usage</h3>
            <span style={{marginLeft:"auto",fontSize:11,color:"#334155"}}>
              {d.total_requests.toLocaleString()} total
            </span>
          </div>
          {(d.provider_breakdown||[]).map(p=>{
            const meta=PROVIDER_META[p.provider]??PROVIDER_META.unknown;
            return <ProviderBar key={p.provider} name={meta.label} pct={p.pct}
              requests={p.requests} color={meta.color} icon={meta.icon}/>;
          })}
        </div>

        {/* routing tier donut */}
        <div className="rsd-card" style={{background:"rgba(13,17,32,0.8)",
          border:"1px solid rgba(255,255,255,0.06)",borderRadius:16,padding:"1.5rem",
          boxShadow:"0 4px 24px rgba(0,0,0,0.3)"}}>
          <div style={{display:"flex",alignItems:"center",gap:8,marginBottom:4}}>
            <Cpu size={16} color="#6366f1"/>
            <h3 style={{fontSize:14,fontWeight:700,color:"#e2e8f0",margin:0}}>Routing Tier</h3>
          </div>
          <p style={{fontSize:11,color:"#334155",marginBottom:12,marginTop:2}}>
            Cheap = Groq/Flash · Mid = GPT-3.5 · High = GPT-4/Claude
          </p>
          <ResponsiveContainer width="100%" height={200}>
            <PieChart>
              <Pie data={tierData} cx="50%" cy="50%" innerRadius={55} outerRadius={85}
                paddingAngle={3} dataKey="value" strokeWidth={0}>
                {tierData.map(t=>(
                  <Cell key={t.name} fill={TIER_COLORS[t.name]??"#6366f1"}/>
                ))}
              </Pie>
              <Tooltip content={({active,payload})=>active&&payload?.[0]?(
                <div style={{background:"rgba(13,17,32,0.97)",border:"1px solid rgba(255,255,255,0.1)",
                  borderRadius:8,padding:"8px 12px",fontSize:12,color:"#e2e8f0"}}>
                  <b style={{color:TIER_COLORS[payload[0].name]??"#6366f1"}}>{payload[0].name}</b>
                  {": "}{payload[0].value.toFixed(1)}%
                </div>
              ):null}/>
            </PieChart>
          </ResponsiveContainer>
          <div style={{display:"flex",flexWrap:"wrap",gap:"8px 16px",marginTop:8}}>
            {tierData.map(t=>(
              <div key={t.name} style={{display:"flex",alignItems:"center",gap:5}}>
                <span style={{width:8,height:8,borderRadius:2,flexShrink:0,
                  background:TIER_COLORS[t.name]??"#6366f1"}}/>
                <span style={{fontSize:11,color:"#64748b"}}>
                  {t.name} <b style={{color:"#94a3b8"}}>{t.value.toFixed(0)}%</b>
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* daily savings area chart */}
      <div className="rsd-card" style={{background:"rgba(13,17,32,0.8)",
        border:"1px solid rgba(255,255,255,0.06)",borderRadius:16,padding:"1.5rem",
        boxShadow:"0 4px 24px rgba(0,0,0,0.3)"}}>
        <div style={{display:"flex",alignItems:"center",gap:8,marginBottom:16}}>
          <Activity size={16} color="#6366f1"/>
          <h3 style={{fontSize:14,fontWeight:700,color:"#e2e8f0",margin:0}}>
            Daily Cost — Baseline vs Actual
          </h3>
          <span style={{marginLeft:"auto",fontSize:11,color:"#334155"}}>{d.period_days}-day window</span>
        </div>
        <ResponsiveContainer width="100%" height={220}>
          <AreaChart data={d.daily_trend??[]} margin={{top:4,right:4,bottom:0,left:0}}>
            <defs>
              <linearGradient id="gbBase" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%"  stopColor="#f43f5e" stopOpacity={0.3}/>
                <stop offset="95%" stopColor="#f43f5e" stopOpacity={0}/>
              </linearGradient>
              <linearGradient id="gbActual" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%"  stopColor="#10b981" stopOpacity={0.3}/>
                <stop offset="95%" stopColor="#10b981" stopOpacity={0}/>
              </linearGradient>
            </defs>
            <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.04)" vertical={false}/>
            <XAxis dataKey="date" tick={{fontSize:10,fill:"#475569"}} tickLine={false} axisLine={false}
              interval={Math.ceil((d.daily_trend?.length??7)/7)}/>
            <YAxis tick={{fontSize:10,fill:"#475569"}} tickLine={false} axisLine={false}
              tickFormatter={v=>`$${v.toFixed(2)}`} width={52}/>
            <Tooltip content={<DarkTooltip/>}/>
            <Legend wrapperStyle={{fontSize:11,color:"#64748b",paddingTop:12}}
              formatter={(val,entry)=><span style={{color:entry.color,fontWeight:600}}>{val}</span>}/>
            <Area type="monotone" dataKey="baseline" name="Without PromptPilot"
              stroke="#f43f5e" strokeWidth={1.5} fill="url(#gbBase)" dot={false}/>
            <Area type="monotone" dataKey="actual"   name="With PromptPilot"
              stroke="#10b981" strokeWidth={2}   fill="url(#gbActual)" dot={false}/>
          </AreaChart>
        </ResponsiveContainer>
      </div>

      {/* footer */}
      <p style={{fontSize:11,color:"#1e293b",textAlign:"center",marginTop:20}}>
        Baseline cost estimated using GPT-4o pricing ($0.005/1K tokens avg).
        Actual cost recorded from provider invoices via CostLedger.
        {isDemo&&" • Live data available once requests flow through the router."}
        {lastRefresh&&` • Refreshed ${lastRefresh.toLocaleTimeString()}`}
      </p>
    </div>
  );
}