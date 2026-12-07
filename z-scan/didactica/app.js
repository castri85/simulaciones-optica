'use strict';
(() => {
  const M = window.ZScanModel;
  const $ = id => document.getElementById(id);
  let darkTheme = false;
  function setTheme(theme) {
    darkTheme = theme === 'dark';
    document.documentElement.dataset.theme = darkTheme ? 'dark' : 'light';
    $('theme').value = darkTheme ? 'dark' : 'light';
    document.querySelector('meta[name="theme-color"]').content = darkTheme ? '#101722' : '#ffffff';
    try { localStorage.setItem('zscan-theme', $('theme').value); } catch {}
  }
  try { setTheme(localStorage.getItem('zscan-theme')); } catch { setTheme('light'); }
  const NS = 'http://www.w3.org/2000/svg';
  const duration = 42, particleCount = 180, flightLength = 718, particleSpeed = 240;
  const state = {time: 0, playing: false, speed: 1, material: 1, order: 0, absorption: 'none', aperture: 'closed', radius: 16};
  state.strength = 0.5;
  state.multiphotonLoss = 0.4;
  state.rayleighMM = 1.5;
  state.zMinMM = -10;
  state.zMaxMM = 10;
  state.graphView = 'ratio';
  state.apertureDiameterMM = M.referenceApertureDiameterMM;
  let derived;
  function updateInteraction() {
    derived = {
      phase: state.material * 0.5 * state.strength,
      loss: state.order ? state.multiphotonLoss : 0,
      rayleigh: state.rayleighMM / 1000,
      radius: M.collectionRadius(state.apertureDiameterMM),
      linearTransmission: 1
    };
    state.radius = derived.radius;
  }
  updateInteraction();
  const clamp = (v,a,b) => Math.max(a,Math.min(b,v));
  const ease = v => v*v*(3-2*v);
  const scanCoordinate = () => state.zMinMM + (state.zMaxMM-state.zMinMM)*clamp((state.time-13)/22,0,1);
  const position = () => scanCoordinate() / state.rayleighMM;
  const visibility = () => ease(clamp((state.time-7)/3,0,1));
  const options = () => ({opticalDepth: (state.absorption==='saturable'?0.7:state.absorption==='linear'?0.7*state.strength:0)*visibility(), saturation: state.absorption==='saturable', saturationRatio:5*state.strength, radius: derived.radius, phase: Math.abs(derived.phase), intensity: 1, sign: state.material, order: state.order, loss: derived.loss, aperture: state.aperture, visibility: visibility(), pulsed:true});
  let chartWidth = 600, chartMinimum = 0.9, chartMaximum = 1.1;
  const chartX = z => 59+(z-state.zMinMM)/(state.zMaxMM-state.zMinMM)*(chartWidth-78);
  const chartY = y => 288-(y-chartMinimum)/(chartMaximum-chartMinimum)*269;
  function svgNode(tag, attrs, parent) {
    const node = document.createElementNS(NS,tag);
    Object.entries(attrs).forEach(([k,v]) => node.setAttribute(k,v));
    parent.appendChild(node); return node;
  }
  function drawGrid() {
    const grid = $('chart-grid'); grid.replaceChildren();
    Array.from({length:9},(_,i)=>chartMinimum+i*(chartMaximum-chartMinimum)/8).forEach(t => {
      svgNode('line',{x1:59,x2:chartWidth-19,y1:chartY(t),y2:chartY(t),stroke:'#cad6dd','stroke-width':1,'stroke-dasharray':t===1?'4 4':'0'},grid);
      const label=svgNode('text',{x:49,y:chartY(t)+4,'text-anchor':'end',class:'chart-label'},grid); label.textContent=t.toFixed(chartMaximum-chartMinimum<0.15?3:2);
    });
    const tickCount=chartWidth<400?2:4, span=state.zMaxMM-state.zMinMM;
    const digits=span<1?3:2;
    for(let i=0;i<=tickCount;i++) {
      const z=state.zMinMM+span*i/tickCount;
      svgNode('text',{x:chartX(z),y:305,'text-anchor':'middle',class:'chart-label'},grid).textContent=Number(z.toFixed(digits));
    }
    if(state.zMinMM<=0&&state.zMaxMM>=0) svgNode('line',{x1:chartX(0),x2:chartX(0),y1:19,y2:288,stroke:'#cad6dd','stroke-width':1},grid);
    svgNode('rect',{x:59,y:19,width:chartWidth-78,height:269,fill:'none',stroke:'#cad6dd','stroke-width':1},grid);
    if(chartMinimum<=1&&chartMaximum>=1) svgNode('line',{x1:59,x2:chartWidth-19,y1:chartY(1),y2:chartY(1),stroke:'#cad6dd','stroke-width':1,'stroke-dasharray':'4 4'},grid);
  }
  const particles = Array.from({length:particleCount},() => svgNode('circle',{r:1.45,fill:'#118c80',opacity:0.8},$('photons')));
  const chapters = ['REFERENCE','SAMPLE','TRANSLATION','RESPONSE'];
  function story(response) {
    const chapter = state.time<7?0:state.time<13?1:state.time<35?2:3;
    let title='Gaussian reference', copy='I(0,z) / I₀ = [1 + (z / zᵣ)²]⁻¹';
    if(chapter>0) {
      if(state.absorption==='saturable') {
        title='Saturable absorption';
        copy=state.aperture==='open'
          ? 'The central peak represents reduced absorption at high intensity. T / T₀ is normalized to the low-intensity transmission.'
          : state.graphView==='ca'?'CA includes both nonlinear absorption and refractive redistribution.':'CA/OA compares the collected fraction with its linear reference; spatial absorption can leave a residual response.';
      } else if(state.absorption==='linear') {
        title='Linear absorption';
        copy='Packets are absorbed at the sample. The normalized open-aperture trace remains unity because the loss is independent of intensity.';
      } else if(state.order) {
        title=state.aperture==='open'?'Multiphoton absorption':'Combined closed-aperture response';
        copy=state.aperture==='open'
          ? state.order+'PA depletes the beam core near focus. With complete collection, changing the sign of n₂ leaves this absorption trace unchanged in the thin-sample model.'
          : state.graphView==='ca'?'The closed-aperture trace includes absorption and refraction.':'CA/OA reduces the common absorption contribution; spatially nonuniform absorption can leave a residual signal.';
      } else {
        title=state.aperture==='open'?'Open-aperture reference':'Refractive response';
        copy=state.aperture==='open'?'Pure refraction conserves integrated transmitted power.'
          : state.material===0?'CA / OA = 1':state.material>0?'Positive n₂ produces a valley–peak sequence.':'Negative n₂ produces a peak–valley sequence.';
      }
    }
    document.querySelector('.illustrative').textContent=state.aperture==='open'?'Open aperture':`Closed aperture · S = ${response.baseline.toFixed(3)}`;
    $('chapter-label').textContent='0'+(chapter+1)+' / '+chapters[chapter];
    $('scene-number').textContent='0'+(chapter+1);
    if($('scene-title').textContent!==title)$('scene-title').textContent=title;
    if($('scene-copy').textContent!==copy)$('scene-copy').textContent=copy;
    document.querySelectorAll('.chapters button').forEach((b,i) => {
      b.classList.toggle('active',i===chapter);
      if(i===chapter)b.setAttribute('aria-current','step');else b.removeAttribute('aria-current');
    });
  }
  function beam(response,profile) {
    const x=position(), sx=420+140*scanCoordinate()/Math.max(Math.abs(state.zMinMM),Math.abs(state.zMaxMM),0.1);
    const drawnRayleigh=state.rayleighMM*14;
    const waist=M.width(1)/Math.sqrt(1+((758-420)/drawnRayleigh)**2);
    const drawnRadius = Math.min(75, state.radius);
    const base = p => {
      const axialPosition = state.aperture === 'open' ? p : Math.min(p, 758);
      return waist * Math.sqrt(1 + ((Math.max(196, axialPosition) - 420) / drawnRayleigh) ** 2);
    };
    let sum=0,moment=0;
    for(let i=0;i<profile.length;i++) {
      const rho=3*i/(profile.length-1),weight=profile[i]*rho;
      sum+=weight;moment+=weight*rho*rho;
    }
    const change=state.aperture==='open'?Math.sqrt(2*moment/sum):M.width(response.ratio)/M.width(1);
    const width=p => base(p)*(1+(change-1)*ease(clamp((p-sx)/(758-sx),0,1)));
    const silhouette=(start,end) => {
      const top=[],bottom=[];
      for(let p=start;p<end;p+=2){top.push(`${p},${(153-width(p)).toFixed(2)}`);bottom.push(`${p},${(153+width(p)).toFixed(2)}`);}
      top.push(`${end},${153-width(end)}`);bottom.push(`${end},${153+width(end)}`);
      return 'M'+top.join('L')+'L'+bottom.reverse().join('L')+'Z';
    };
    $('beam-area').setAttribute('d',silhouette(140,sx));
    $('beam-output').setAttribute('d',silhouette(sx,858));
    $('beam-output').setAttribute('opacity',response.openFlux);
    const top=[],bottom=[],ref=[];
    for(let p=140;p<=858;p+=2){top.push(`${p},${153-width(p)}`);bottom.push(`${p},${153+width(p)}`);ref.push(`${p},${153-base(p)}`);}
    $('beam-top').setAttribute('d','M'+top.join('L'));
    $('beam-bottom').setAttribute('d','M'+bottom.join('L'));
    $('reference-beam').setAttribute('d','M'+ref.join('L'));
    $('sample').setAttribute('transform',`translate(${sx},0)`);
    $('sample').style.opacity=visibility();
    $('sample-position').textContent=`z = ${Number((x*derived.rayleigh*1000).toFixed(2))} mm`;
    $('sample-intensity').textContent=`I(0,z) / I₀ = ${M.incident(x).toFixed(3)} · Transmitted = ${(100*response.openFlux).toFixed(1)}% · Absorbed = ${(100*(1-response.openFlux)).toFixed(1)}%`;
    $('aperture-throughput').textContent=`Detected power / Pin = ${(response.flux*derived.linearTransmission*100).toFixed(1)}%`;
    $('collection-value').textContent = state.aperture === 'open'
      ? 'Full collection · S = 100%'
      : `Reference collection S = ${(response.baseline * 100).toFixed(1)}%`;
    $('collection-power').textContent = `Detected now: ${(response.flux * 100).toFixed(1)}% of incident power`;
    $('focus-zone').style.opacity='1';
    $('aperture').querySelector('path').setAttribute('d',`M758 72V${153-drawnRadius}M758 ${153+drawnRadius}V234`);
    $('aperture').style.opacity=state.aperture==='open'?'0':'1';
    $('post-aperture-clip').setAttribute('y',state.aperture==='open'?36:153-drawnRadius);
    $('post-aperture-clip').setAttribute('height',state.aperture==='open'?216:2*drawnRadius);
    particles.forEach((node,i) => {
      const travel=state.time*particleSpeed+i*flightLength/particleCount;
      const px=140+travel%flightLength;
      const id=i+particleCount*Math.floor(travel/flightLength);
      const p=M.packet(id);
      const survived=p.absorptionDraw<M.packetTransmission(p.u,x,options());
      const accepted=state.aperture==='open'||p.collectionDraw<response.acceptance;
      const hidden=(px>=sx&&!survived)||(px>758&&!accepted);
      const mix=ease(clamp((px-sx)/(758-sx),0,1));
      const outputRadial=Math.sqrt(-Math.log1p(-p.collectionDraw)/2);
      node.setAttribute('cx',px);node.setAttribute('cy',153+(p.radial*(1-mix)+outputRadial*mix)*Math.cos(p.angle)*width(px));
      node.setAttribute('opacity',hidden?0:.8);
    });
    return change;
  }
  const ctx=$('spot').getContext('2d');
  function spot(profile) {
    ctx.clearRect(0,0,320,160);
    const spotScale=75/Math.max(3*M.width(1),state.radius);
    const radius=3*spotScale*M.width(1);
    const glow=ctx.createRadialGradient(160,80,0,160,80,radius);
    for(let i=0;i<profile.length;i++) {
      const r=i/(profile.length-1);
      const alpha=Math.min(.98,.75*profile[i]);
      glow.addColorStop(r,darkTheme?`rgba(138,241,214,${alpha})`:`rgba(8,125,113,${alpha})`);
    }
    ctx.fillStyle=glow;ctx.fillRect(160-radius,80-radius,2*radius,2*radius);
    if(state.aperture==='closed') {
      ctx.setLineDash([3,4]);ctx.strokeStyle=darkTheme?'#adbdca':'#738b98';ctx.lineWidth=1.3;
      ctx.beginPath();ctx.arc(160,80,spotScale*state.radius,0,Math.PI*2);ctx.stroke();ctx.setLineDash([]);
    }
    document.querySelector('.spot-legend').style.visibility=state.aperture==='closed'?'visible':'hidden';
  }
  let curveCache={key:'',points:[]};
  let savedRuns=[],nextRun=1;
  const runColors=['#a56ce3','#d97724','#448ce5','#d5518c','#70a63d','#b89122'];
  function currentRun() {
    const opts={...options(),visibility:1,opticalDepth:state.absorption==='saturable'?0.7:state.absorption==='linear'?0.7*state.strength:0};
    const key=JSON.stringify([opts,state.rayleighMM,state.zMinMM,state.zMaxMM,state.aperture==='closed'?state.graphView:'oa']);
    if(curveCache.key!==key) {
      curveCache={key,settings:{detection:state.aperture,graphView:state.graphView,n2:state.material,absorption:state.absorption,strength:state.strength,multiphotonLoss:state.multiphotonLoss,rayleighMM:state.rayleighMM,diameterMM:state.apertureDiameterMM,zMinMM:state.zMinMM,zMaxMM:state.zMaxMM},points:Array.from({length:401},(_,i) => {
        const x=state.zMinMM+(state.zMaxMM-state.zMinMM)*i/400,r=M.response(x/state.rayleighMM,opts);
        return {x,y:M.displayedTransmission(r,opts.aperture,state.graphView),rawNormalized:r.transmission,oaNormalized:r.openFlux/r.referenceTransmission,openFlux:r.openFlux,detectedFlux:r.flux,referenceCollection:opts.aperture==='open'?1:r.baseline};
      })};
    }
    return curveCache;
  }
  function plot(response) {
    const current=currentRun();
    const displayed=M.displayedTransmission(response,state.aperture,state.graphView);
    const values = [current,...savedRuns].flatMap(run=>run.points.map(p=>p.y));
    values.push(1, displayed);
    const low = Math.min(...values), high = Math.max(...values);
    const padding = Math.max(0.005, (high - low) * 0.05);
    const step = Math.pow(10,Math.floor(Math.log10(high-low+2*padding))-1);
    const maximum = Math.ceil((high+padding)/step)*step;
    const minimum = Math.max(0, Math.floor((low-padding)/step)*step);
    if (minimum !== chartMinimum || maximum !== chartMaximum) {
      chartMinimum = minimum; chartMaximum = maximum; drawGrid();
    }
    const end=scanCoordinate();let all='',part='';
    curveCache.points.forEach(({x,y},i) => {
      const p=`${chartX(x).toFixed(2)},${chartY(y).toFixed(2)}`;
      all+=(i?'L':'M')+p;if(x<=end)part+=(i?'L':'M')+p;
    });
    part+='L'+chartX(end).toFixed(2)+','+chartY(displayed).toFixed(2);
    $('curve-ghost').setAttribute('d',state.time>=35?all:'');$('curve-ghost').setAttribute('clip-path','url(#chart-clip)');$('curve').setAttribute('d',part);
    const comparison=$('comparison-curves');comparison.replaceChildren();
    for(const run of savedRuns) {
      const d=run.points.map(({x,y},i)=>(i?'L':'M')+chartX(x).toFixed(2)+','+chartY(y).toFixed(2)).join('');
      svgNode('path',{d,fill:'none',stroke:run.color,'stroke-width':2,'stroke-dasharray':'5 3','clip-path':'url(#chart-clip)'},comparison);
    }
    $('chart-cursor').setAttribute('x1',chartX(end));$('chart-cursor').setAttribute('x2',chartX(end));
    $('chart-point').setAttribute('cx',chartX(end));$('chart-point').setAttribute('cy',chartY(displayed));
    const label=state.aperture==='open'?'T_OA':state.graphView==='ca'?'T_CA':'T_CA / T_OA';
    $('chart-title').textContent=state.aperture==='open'?'OPEN-APERTURE TRANSMITTANCE':state.graphView==='ca'?'CLOSED-APERTURE TRANSMITTANCE':'CLOSED / OPEN TRANSMITTANCE';
    $('graph-view').disabled=state.aperture==='open';
    $('graph-view-note').textContent=state.aperture==='open'?'Open aperture displays OA.':'Choose normalized CA or CA/OA.';
    $('chart-y-label').textContent=label;
    $('chart').setAttribute('aria-label',label+' versus sample position');
    $('transmission-value').textContent=label+' = '+displayed.toFixed(3);
  }
  function updateRunLegend() {
    const legend=$('run-legend');legend.replaceChildren();
    for(const run of savedRuns) {
      const item=document.createElement('span');
      item.className='run-key';item.style.setProperty('--run-color',run.color);
      const s=run.settings;
      item.textContent=`Run ${run.id} · ${s.detection==='open'?'OA':s.graphView==='ca'?'CA':'CA/OA'} · n₂ ${s.n2>0?'+':s.n2<0?'−':'0'} · ${s.absorption} · interaction ${Math.round(100*s.strength)}%${/^[234]$/.test(s.absorption)?' · focal loss '+Number((100*s.multiphotonLoss).toFixed(1))+'%':''} · zᵣ ${s.rayleighMM.toFixed(2)} mm · z [${s.zMinMM}, ${s.zMaxMM}] mm${s.detection==='closed'?' · Ø '+s.diameterMM.toFixed(2)+' mm':''}`;
      legend.append(item);
    }
    $('clear-runs').disabled=!savedRuns.length;
  }
  $('keep-run').addEventListener('click',()=>{
    const run=currentRun();
    if(savedRuns.some(r=>r.key===run.key))return;
    savedRuns.push({...run,id:nextRun,color:runColors[(nextRun++-1)%runColors.length]});
    updateRunLegend();render();
  });
  $('clear-runs').addEventListener('click',()=>{
    savedRuns=[];nextRun=1;curveCache={key:'',points:[]};
    updateRunLegend();setPlaying(false);state.time=35;render();
  });
  $('export-runs').addEventListener('click',()=>{
    const rows=['run,detection,displayed_quantity,n2_sign,absorption,interaction_strength,multiphoton_focal_loss,rayleigh_mm,aperture_diameter_mm,z_mm,z_over_zR,displayed_transmittance,raw_ca_or_oa_normalized,oa_normalized,open_power_over_incident,detected_power_over_incident,reference_collection'];
    for(const run of [...savedRuns,{...currentRun(),id:'current'}]) {
      const s=run.settings;
      for(const p of run.points) rows.push([run.id,s.detection,s.detection==='open'?'OA':s.graphView==='ca'?'CA':'CA_over_OA',s.n2,s.absorption,s.strength,/^[234]$/.test(s.absorption)?s.multiphotonLoss:'',s.rayleighMM,s.detection==='closed'?s.diameterMM:'',p.x,p.x/s.rayleighMM,p.y,p.rawNormalized,p.oaNormalized,p.openFlux,p.detectedFlux,p.referenceCollection].map(v=>typeof v==='number'?v.toPrecision(10):v).join(','));
    }
    const url=URL.createObjectURL(new Blob([rows.join('\r\n')+'\r\n'],{type:'text/csv;charset=utf-8'}));
    const link=document.createElement('a');link.href=url;link.download='z-scan-runs.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
  updateRunLegend();
  function render() {
    updateInteraction();
    const response=M.response(position(),options());
    updateEquations(response);
    const profile=M.farField(position(),options(),3,true).samples;
    story(response);beam(response,profile);spot(profile);plot(response);
    $('timeline').value=state.time;
    $('time').textContent=`0:${String(Math.floor(state.time)).padStart(2,'0')} / 0:42`;
  }
  function setPlaying(playing) {
    state.playing=playing;
    $('play').innerHTML=playing?'Ⅱ <span>Pause</span>':'▶ <span>Play</span>';
    $('play').setAttribute('aria-label',playing?'Pause animation':'Play animation');
  }
  $('play').addEventListener('click',() => {if(state.time>=35)state.time=0;setPlaying(!state.playing);render();});
  $('restart').addEventListener('click',() => {state.time=0;setPlaying(false);render();});
  $('timeline').addEventListener('input',e => {state.time=Number(e.target.value);render();});
  $('speed').addEventListener('change',e => state.speed=Number(e.target.value));
  document.querySelectorAll('.chapters button').forEach(b => b.addEventListener('click',() => {state.time=Number(b.dataset.time);render();}));
  function refreshControls() {
    if (!state.playing && state.time < 13) state.time = 35;
    render();
  }
  $('response-type').addEventListener('change', e => {
    state.material=e.target.value==='none'?0:e.target.value==='negative'?-1:1;
    refreshControls();
  });
  $('absorption-mode').addEventListener('change', e => {
    state.absorption=e.target.value;
    state.order=/^[234]$/.test(state.absorption)?Number(state.absorption):0;
    refreshControls();
  });
  $('detection-mode').addEventListener('change', e => {
    state.aperture=e.target.value;refreshControls();
  });
  $('graph-view').addEventListener('change', e => {
    state.graphView=e.target.value;refreshControls();
  });
  $('interaction-strength').addEventListener('input', e => {
    state.strength=Number(e.target.value);refreshControls();
  });
  $('multiphoton-loss').addEventListener('input', e => {
    state.multiphotonLoss=Number(e.target.value);refreshControls();
  });
  $('spatial-width').addEventListener('input', e => {
    state.rayleighMM=Number(e.target.value);drawGrid();refreshControls();
  });
  $('aperture-diameter').addEventListener('input', e => {
    state.apertureDiameterMM = Number(e.target.value);
    refreshControls();
  });
  $('apply-range').addEventListener('click',()=>{
    const minInput=$('z-min'),maxInput=$('z-max');
    const min=minInput.valueAsNumber,max=maxInput.valueAsNumber;
    const valid=Number.isFinite(min)&&Number.isFinite(max)&&min>=-20&&max<=20&&max-min>=0.1-1e-12;
    $('range-status').dataset.invalid=String(!valid);
    minInput.setAttribute('aria-invalid',String(!valid));maxInput.setAttribute('aria-invalid',String(!valid));
    if(!valid) {
      $('range-status').textContent='Enter numbers from −20 to 20 mm, with End at least 0.1 mm after Start.';
      return;
    }
    state.zMinMM=min;state.zMaxMM=max;
    $('range-status').textContent='Range: −20 to 20 mm; minimum span: 0.1 mm.';
    drawGrid();refreshControls();
  });
  function updateEquations(response){
    const saturable=state.absorption==='saturable';
    const linear=state.absorption==='linear';
    const absorbing=state.absorption!=='none';
    const refractive=state.material!==0;
    $('strength-value').textContent=Math.round(state.strength*100)+'%';
    $('multiphoton-value').textContent=Number((state.multiphotonLoss*100).toFixed(1))+'%';
    $('multiphoton-loss').disabled=!state.order;
    $('multiphoton-detail').textContent=state.order
      ? 'On-axis focal peak-intensity loss · '+state.order+'PA'
      : 'Select 2PA, 3PA or 4PA.';
    $('width-value').textContent=state.rayleighMM.toFixed(2)+' mm';
    $('aperture-diameter-value').textContent=state.apertureDiameterMM.toFixed(2)+' mm';
    $('aperture-diameter').disabled=state.aperture==='open';
    const phaseText='ΔΦ₀ = '+derived.phase.toFixed(3)+' rad';
    const absorptionText=saturable?'I₀ / Isat = '+(5*state.strength).toFixed(2)
      : linear?'αL = '+(0.7*state.strength).toFixed(3)
      : '';
    $('strength-detail').textContent=[refractive?phaseText:'',absorptionText].filter(Boolean).join(' · ')||'No active interaction';
    $('kerr-equation').toggleAttribute('hidden',!refractive);
    $('absorption-equation').toggleAttribute('hidden',!state.order);
    $('saturable-equation').toggleAttribute('hidden',!saturable);
    $('linear-equation').toggleAttribute('hidden',!linear);
    $('reference-equation').toggleAttribute('hidden',refractive||absorbing);
    $('response-detail').textContent=(state.aperture==='open'?'Open aperture · T_OA':`${state.graphView==='ca'?'Closed aperture':'Closed / open'} · S = ${response.baseline.toFixed(3)}`)
      +' · n₂ '+(state.material===0?'= 0':state.material>0?'> 0':'< 0')
      +' · Thin sample, far field; Gaussian pulse energy.';
    $('phase-strength-equation').toggleAttribute('hidden',!refractive);
    $('loss-strength-equation').toggleAttribute('hidden',!state.order);
    $('saturation-strength-equation').toggleAttribute('hidden',!saturable);
    $('interaction-detail').textContent=saturable
      ? 'SA uses fixed α₀L = 0.7. Absolute transmission stays below 100%; the low-intensity-normalized curve can exceed 1.'
      : linear?'Uniform linear loss changes the packet flux; normalization removes its constant attenuation.'
      : state.order&&refractive?'Refraction and focal multiphoton loss are adjusted independently; absorption also affects the accumulated nonlinear phase.'
      : state.order?'Strength sets the focal on-axis loss. The packet flux follows the integrated Gaussian attenuation.'
      : 'Strength sets the effective phase. The open trace is unity for pure refraction.';
    $('spatial-detail').textContent='zᵣ = '+state.rayleighMM.toFixed(2)+' mm · z = '+state.zMinMM+' to '+state.zMaxMM+' mm';
    $('scan-summary').textContent='42 s / '+state.zMinMM+' ≤ z ≤ '+state.zMaxMM+' mm';
  }
  $('fullscreen').addEventListener('click',async() => {
    try {if(document.fullscreenElement)await document.exitFullscreen();else await document.querySelector('.player').requestFullscreen();}
    catch {$('fullscreen').textContent='Use F11 to expand';}
  });
  document.addEventListener('fullscreenchange',() => {$('fullscreen').textContent=document.fullscreenElement?'Exit full screen':'Full screen';});
  $('theme').addEventListener('change', e => {setTheme(e.target.value);render();});
  document.addEventListener('keydown',e => {
    if(e.code==='Space'&&!/INPUT|SELECT|BUTTON|TEXTAREA|SUMMARY/.test(e.target.tagName)){e.preventDefault();$('play').click();}
  });
  let previous=performance.now();
  function tick(now) {
    const dt=Math.min((now-previous)/1000,.1);previous=now;
    if(state.playing&&!document.hidden){state.time=Math.min(duration,state.time+dt*state.speed);if(state.time>=duration)setPlaying(false);render();}
    requestAnimationFrame(tick);
  }
  const resizeChart=new ResizeObserver(() => {
    chartWidth=Math.max(230,$('chart').clientWidth);$('chart').setAttribute('viewBox',`0 0 ${chartWidth} 330`);
    $('chart').querySelector('clipPath rect').setAttribute('width',chartWidth-78);
    $('chart').querySelector('text[text-anchor="middle"]').setAttribute('x',chartWidth/2+20);
    drawGrid();render();
  });
  resizeChart.observe($('chart'));drawGrid();render();requestAnimationFrame(tick);
})();

