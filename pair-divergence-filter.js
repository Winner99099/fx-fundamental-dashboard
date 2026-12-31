/* Pair Divergence currency selector: shared eight-currency checkbox model. */
(() => {
  const CODES = ["USD","EUR","GBP","JPY","CHF","CAD","AUD","NZD"];
  const ORDER = ["EUR","GBP","AUD","NZD","USD","CAD","CHF","JPY"];
  const $ = id => document.getElementById(id);
  const selected = () => [...document.querySelectorAll(".divergence-currency-check:checked")].map(x => x.value);
  const root = $("view-pair-divergence");
  if (!root) return;

  const historyControls = root.querySelector(".history-controls");
  if (historyControls) {
    historyControls.innerHTML = '<div class="divergence-currency-filter strength-filter" id="divergence-currency-filter">' +
      '<div class="strength-filter-actions"><span class="tag tag-neutral" id="divergence-currency-count">8 / 8 SELECTED</span>' +
      '<button type="button" class="text-button" id="divergence-currency-select-all">Select all</button>' +
      '<button type="button" class="text-button" id="divergence-currency-clear-all">Clear</button></div>' +
      '<div class="strength-filter-options">' + CODES.map(c => '<label><input type="checkbox" class="divergence-currency-check" value="' + c + '" checked><span>' + c + '</span></label>').join("") +
      '</div></div><label class="history-type-label" for="pair-history-type-filter">Change type</label><select id="pair-history-type-filter" class="select"><option value="ALL">All changes</option><option value="REVERSAL">Bias changes</option><option value="THRESHOLD">±1 / ±2 crossings</option><option value="STRENGTHENING">Divergence strengthening</option><option value="WEAKENING">Divergence weakening</option><option value="BASELINE">Initial baseline</option></select>';
  }

  const watch = $("overview-pairs");
  const renderWatch = () => {
    if (!watch || typeof snapshot === "undefined" || !snapshot) return;
    const codes = selected(), byCode = Object.fromEntries((snapshot.currencies || []).map(c => [c.code,c]));
    const pairs = [];
    for (let i=0;i<ORDER.length;i++) for (let j=i+1;j<ORDER.length;j++) {
      const b=ORDER[i], q=ORDER[j];
      if (!codes.includes(b) || !codes.includes(q) || !byCode[b] || !byCode[q]) continue;
      const bs=byCode[b].score, qs=byCode[q].score;
      pairs.push({pair:b+"/"+q,spread:bs==null||qs==null?null:Number(bs)-Number(qs)});
    }
    pairs.sort((a,b)=>a.spread==null?1:b.spread==null?-1:Math.abs(b.spread)-Math.abs(a.spread));
    const thresholds=[...document.querySelectorAll(".divergence-threshold-check:checked")].map(x=>Number(x.value)).filter(Number.isFinite);
    const threshold=thresholds.length?Math.min(...thresholds):null;
    const shown=threshold==null?pairs.slice(0,5):pairs.filter(p=>p.spread!=null&&Math.abs(p.spread)>=threshold);
    const desc=$("divergence-watch-description"), count=$("divergence-watch-count");
    if(desc) desc.textContent=threshold==null?"Top 5 pairs from selected currencies · ranked by absolute structural spread":"Selected-currency pairs with absolute structural spread ≥ "+threshold.toFixed(2);
    if(count) count.textContent=threshold==null?"TOP 5 PAIRS":shown.length+" QUALIFYING PAIRS";
    watch.innerHTML=shown.length?shown.map(p=>'<div class="source-row"><div><b>'+p.pair+'</b><small>Structural variance: '+(p.spread>0?"+":"")+p.spread.toFixed(2)+' · '+(p.spread>0?"Base stronger":p.spread<0?"Quote stronger":"Neutral")+'</small></div><a class="text-button" href="./pair-research.html?pair='+encodeURIComponent(p.pair.replace("/","-"))+'">View Fundamental Analysis ↗</a></div>').join(""):'<div class="empty">Select at least two currencies and ensure their scores are available.</div>';
  };

  const renderHistory = () => {
    const data = typeof pairDivergenceHistory !== "undefined" ? pairDivergenceHistory : null;
    const target=$("pair-divergence-history"), summary=$("pair-history-summary"), status=$("pair-history-status");
    if(!target) return;
    const codes=selected(), pairs=data?.pairs||{};
    const keys=Object.keys(pairs).filter(pair=>{const [b,q]=pair.split("/");return codes.includes(b)&&codes.includes(q);});
    const type=$("pair-history-type-filter")?.value||"ALL";
    const all=keys.flatMap(pair=>(pairs[pair].history||[]).map(item=>({...item,pair}))).sort((a,b)=>new Date(b.timestamp)-new Date(a.timestamp));
    const trend=item=>{
      if(item.previous_spread==null||item.spread==null)return "BASELINE";
      const prev=Number(item.previous_spread), next=Number(item.spread);
      if(!Number.isFinite(prev)||!Number.isFinite(next))return "BASELINE";
      if(prev*next<0)return "REVERSAL";
      const delta=Math.abs(next)-Math.abs(prev);
      if(Math.abs(delta)<0.05)return "STABLE";
      return delta>0?"STRENGTHENING":"WEAKENING";
    };
    const classify=item=>{
      const e=item.events||[];
      if(e.includes("bias_change"))return "REVERSAL";
      if(e.some(x=>x.endsWith("_crossed")||x.endsWith("_lost")))return "THRESHOLD";
      return trend(item);
    };
    const rows=all.filter(x=>type==="ALL"||classify(x)===type).slice(0,keys.length===28?60:100);
    const reversals=all.filter(x=>classify(x)==="REVERSAL").length;
    const thresholdEvents=all.filter(x=>(x.events||[]).some(e=>e==="threshold_2_crossed"||e==="threshold_2_lost")).length;
    const timestamps=Object.values(pairs).flatMap(p=>(p.history||[]).map(x=>new Date(x.timestamp).getTime())).filter(Number.isFinite);
    const firstRecorded=timestamps.length?new Date(Math.min(...timestamps)):null;
    if(status)status.textContent=data?"TRACKING SINCE "+(firstRecorded?firstRecorded.toLocaleDateString("en-SG",{timeZone:"Asia/Singapore",day:"2-digit",month:"short",year:"numeric"}):"—"):"HISTORY UNAVAILABLE";
    if(summary)summary.innerHTML='<div class="history-stat"><b>'+all.length+'</b><small>Recorded changes</small></div><div class="history-stat"><b>'+reversals+'</b><small>Bias changes</small></div><div class="history-stat"><b>'+thresholdEvents+'</b><small>±2 threshold events</small></div>';
    if(!rows.length){target.innerHTML='<div class="empty">No changes match the selected currencies and change type.</div>';return;}
    const fmt=v=>v==null?"—":(Number(v)>0?"+":"")+Number(v).toFixed(2);
    target.innerHTML=rows.map(item=>{
      const date=new Date(item.timestamp).toLocaleString("en-SG",{timeZone:"Asia/Singapore",day:"2-digit",month:"short",year:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});
      const kind=classify(item), direction=trend(item);
      const tone=kind==="REVERSAL"?"history-reversal":kind==="THRESHOLD"?"history-threshold":direction==="STRENGTHENING"?"history-strengthening":direction==="WEAKENING"?"history-weakening":"history-stable";
      const trendLabel=({STRENGTHENING:"Divergence strengthening",WEAKENING:"Divergence weakening",STABLE:"Divergence stable",REVERSAL:"Directional reversal",BASELINE:"Baseline"})[direction];
      const labels=(item.events||[]).map(e=>({bias_change:"Bias changed",threshold_1_crossed:"Crossed ±1",threshold_1_lost:"Lost ±1",threshold_2_crossed:"Crossed ±2",threshold_2_lost:"Lost ±2",baseline:"Initial baseline"}[e]||e.replaceAll("_"," "))).join(" · ");
      return '<div class="history-row history-row-detailed"><div class="history-pair"><b>'+item.pair+'</b><small>'+labels+'</small></div><div class="history-change"><strong>'+fmt(item.previous_spread)+' → '+fmt(item.spread)+'</strong><small>'+(item.previous_bias||"—")+' → '+(item.bias||"UNVERIFIED")+'</small></div><div class="history-detected"><span class="history-kind '+tone+'">'+kind+'</span><span class="history-kind '+tone+'">'+trendLabel+'</span><time>'+date+' SGT</time><small>Detection time</small></div></div>';
    }).join("");
  };

  const update = () => {
    const n=selected().length, badge=$("divergence-currency-count");
    if(badge)badge.textContent=n+" / 8 SELECTED";
    renderWatch();renderHistory();
  };
  root.addEventListener("change",e=>{
    if(e.target?.classList?.contains("divergence-currency-check")||e.target?.classList?.contains("divergence-threshold-check")||e.target?.id==="pair-history-type-filter")update();
  });
  $("divergence-clear-filter")?.addEventListener("click",()=>setTimeout(update,0));
  $("divergence-currency-select-all")?.addEventListener("click",()=>{root.querySelectorAll(".divergence-currency-check").forEach(x=>x.checked=true);update();});
  $("divergence-currency-clear-all")?.addEventListener("click",()=>{root.querySelectorAll(".divergence-currency-check").forEach(x=>x.checked=false);update();});
  const originalRenderPairs=window.renderPairs;
  if(typeof originalRenderPairs==="function") window.renderPairs=function(){originalRenderPairs();update();};
  const originalHistory=window.renderPairDivergenceHistory;
  if(typeof originalHistory==="function") window.renderPairDivergenceHistory=function(){originalHistory();update();};
  update();
})();