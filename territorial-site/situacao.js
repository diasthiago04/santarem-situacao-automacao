"use strict";
(async function () {
  const el = id => document.getElementById(id);
  const fmt = new Intl.DateTimeFormat("pt-BR", {timeZone:"America/Belem",day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"});
  const hora = segundos => fmt.format(new Date(segundos * 1000));
  const num = new Intl.NumberFormat("pt-BR", {maximumFractionDigits:1});
  const nomes = ["Demais áreas","UC federal","Terra indígena","UC e TI"];
  const pal = ["#a43b2b","#1d7352","#7346a1","#a06819"];
  const coresRisco = ["#227149","#85ae4d","#eec338","#d76321","#7c2725"];
  const escalas = {
    0:["mm/h",[.1,1,3,8],["#f2f7fb","#99cbf1","#4e9adc","#2468ae","#382c88"]],
    1:["%",[30,45,60,75],["#a73324","#de8a3c","#e5c558","#a6c8a0","#4f9fa7"]],
    2:["°C",[22,26,30,34],["#6ba7c4","#b5d5b6","#e7d785","#e8a055","#b7412d"]],
    3:["km/h",[8,16,24,32],["#c7e3e9","#84bcca","#4a94ac","#39699c","#483c91"]],
    5:["km/h",[12,24,36,48],["#c7e3e9","#84bcca","#4a94ac","#39699c","#483c91"]],
    chuva24:["mm",[1,5,15,35],["#f2f7fb","#99cbf1","#4e9adc","#2468ae","#382c88"]],
    chuva7:["mm",[1,15,35,75],["#f2f7fb","#99cbf1","#4e9adc","#2468ae","#382c88"]]
  };
  const mapa = L.map("mapa",{preferCanvas:true,zoomSnap:.25,minZoom:3,maxZoom:13});
  mapa.attributionControl.addAttribution("IBGE 2025 · INPE · Open-Meteo");
  L.control.scale({imperial:false}).addTo(mapa);
  for(const [nome,ordem] of [["relevo",220],["nacional",200],["contexto",230],["agua",270],["meteo",310],["limites",350],["perimetros",330],["setas",360],["focos",420],["setores",450]]) mapa.createPane(nome).style.zIndex=ordem;
  let data={}, historico={}, selecionado=null, contagemPedido=0;
  const focoLayer=L.layerGroup().addTo(mapa), climaLayer=L.layerGroup().addTo(mapa), selecaoLayer=L.layerGroup().addTo(mapa);
  const verificar = async (url,op) => {
    const r=await fetch(url,op);
    if(!r.ok) throw Error("HTTP "+r.status);
    return r;
  };
  async function json(url,op) { return (await verificar(url,op)).json(); }
  async function descompactar(valor){
    const stream=new Blob([Uint8Array.from(atob(valor),c=>c.charCodeAt(0))]).stream();
    return new Response(stream.pipeThrough(new DecompressionStream("deflate"))).json();
  }
  const fc=await descompactar(window.CAMADAS_FOGO);
  const recorte=fc.features.find(f=>f.properties.tipo==="recorte");
  const niveis=fc.features.filter(f=>["uc","ti"].includes(f.properties.tipo));
  const recLayer=L.geoJSON(recorte,{pane:"limites",interactive:false,style:{color:"#614520",weight:1.6,fill:false}}).addTo(mapa);
  const relevo=L.imageOverlay("relevo.webp",window.RELEVO_LIMITES,{pane:"relevo",opacity:.49,interactive:false}).addTo(mapa);
  const verRecorte=()=>mapa.fitBounds(recLayer.getBounds(),{padding:[18,18]});
  verRecorte();
  L.geoJSON(niveis,{pane:"limites",interactive:false,smoothFactor:0,style:f=>({color:f.properties.tipo==="uc"?pal[1]:pal[2],weight:1,fill:false})}).addTo(mapa);
  L.circleMarker([-2.438,-54.708],{radius:3,color:"#18362b",fillColor:"#fff",fillOpacity:1,interactive:false}).addTo(mapa)
    .bindTooltip("Santarém",{permanent:true,direction:"top",offset:[0,-2]});
  const limitesNacionais=descompactar(window.ESTADOS_BRASIL).then(g=>{
    L.geoJSON(g,{pane:"nacional",interactive:false,smoothFactor:0,style:{color:"#8c9c91",weight:.85,fillColor:"#f7f8f3",fillOpacity:1}}).addTo(mapa);
  });
  window.TERRITORIOS_NACIONAIS=Object.create(null);
  const lotes=new Map(), carregadas=[];
  const catalogo=window.CATALOGO_TERRITORIOS.map(lote=>({...lote,b:L.latLngBounds([lote.bbox[1],lote.bbox[0]],[lote.bbox[3],lote.bbox[2]])}));
  function carregarTerritorios(){
    for(const lote of catalogo){
      if(lotes.has(lote.id)||!mapa.getBounds().pad(.12).intersects(lote.b))continue;
      const pronto=new Promise((resolve,reject)=>{
        const script=document.createElement("script");
        script.src=lote.arquivo;
        script.onload=()=>{script.remove();resolve(window.TERRITORIOS_NACIONAIS[lote.id]);};
        script.onerror=()=>{script.remove();reject(Error(lote.arquivo));};
        document.head.append(script);
      }).then(descompactar).then(g=>{
        delete window.TERRITORIOS_NACIONAIS[lote.id];
        L.geoJSON(g,{pane:"contexto",smoothFactor:0,interactive:false,style:f=>({color:f.properties.tipo==="uc"?pal[1]:pal[2],weight:.9,opacity:.53,fillOpacity:.16})}).addTo(mapa).eachLayer(l=>carregadas.push(l));
      }).catch(e=>{lotes.delete(lote.id);console.warn(e);});
      lotes.set(lote.id,pronto);
    }
  }
  mapa.on("moveend",carregarTerritorios);
  carregarTerritorios();
  const agua = Promise.all([verificar("agua.js").then(r=>r.text()),verificar("agua_cont.js").then(r=>r.text())]).then(async partes=>{
    const chave=partes.map(txt=>JSON.parse(txt.match(/"[^"]*"/)[0])).join("");
    const geometria=await descompactar(chave);
    L.geoJSON(geometria,{pane:"agua",interactive:false,smoothFactor:0,style:{stroke:false,fillColor:"#7fb7d8",fillOpacity:.55}}).addTo(mapa);
  });
  function dentro(geom,x,y){
    if(geom.type==="GeometryCollection")return geom.geometries.some(g=>dentro(g,x,y));
    const anel=a=>{
      let s=false;
      for(let i=0,j=a.length-1;i<a.length;j=i++){
        const [xi,yi]=a[i],[xj,yj]=a[j];
        if((yi>y)!==(yj>y)&&x<(xj-xi)*(y-yi)/(yj-yi)+xi)s=!s;
      }
      return s;
    };
    const pol=p=>anel(p[0])&&!p.slice(1).some(anel);
    return geom.type==="Polygon"?pol(geom.coordinates):geom.type==="MultiPolygon"&&geom.coordinates.some(pol);
  }
  function badge(texto,cor){
    const s=document.createElement("span"),i=document.createElement("i");
    i.style.background=cor;s.append(i,document.createTextNode(texto));return s;
  }
  function valoresHora(){return Number(el("hora").value||0)}
  function datasPrevisao(){
    const grupos=new Map();
    if(data.tempo?.inicio)for(let i=0;i<72;i++){
      const d=diaLocal(data.tempo.inicio+i*3600);
      if(!grupos.has(d))grupos.set(d,[]);
      grupos.get(d).push(i);
    }
    return [...grupos];
  }
  function opcoesPrevisao(){
    el("hora").replaceChildren();
    if(!data.tempo?.inicio)return;
    if(el("escala-tempo").value==="dia"){
      datasPrevisao().forEach(([dia,hrs],i)=>el("hora").append(new Option(ptDia(dia)+" · "+hrs.length+" h",String(i))));
    }else for(let i=0;i<72;i++)el("hora").append(new Option(hora(data.tempo.inicio+3600*i),String(i)));
  }
  function valorTxt(v,unidade){return Number.isFinite(v)?num.format(v)+" "+unidade:"Indisponível"}
  function direcao(v){
    return Number.isFinite(v)?["N","NE","L","SE","S","SO","O","NO"][Math.round(v/45)%8]+" · "+v+"°":"Indisponível";
  }
  function camposTempo(v){
    return [["Chuva",valorTxt(v[0],"mm/h")],["Umidade relativa",valorTxt(v[1],"%")],["Temperatura",valorTxt(v[2],"°C")],
            ["Vento a 10 m",valorTxt(v[3],"km/h")+" · de "+direcao(v[4])],["Rajada máxima",valorTxt(v[5],"km/h")],
            ["Chuva prevista · 24 h",valorTxt(v[6],"mm")]];
  }
  function diasSecos(p){
    const d=data.risco?.dias_sem_chuva;
    if(!d) return "Indisponível";
    const [[s,w],[n,e]]=d.limites,g=d.grade;
    const lat=y=>Math.log(Math.tan(Math.PI/4+y*Math.PI/360));
    const linha=Math.floor((lat(n)-lat(p.lat))/(lat(n)-lat(s))*g.length);
    const col=Math.floor((p.lng-w)/(e-w)*g[0].length);
    const v=g[linha]?.[col];
    return v>=0?num.format(v)+" · "+d.data:"Indisponível";
  }
  function mostrarPonto(p){
    selecionado=p;
    selecaoLayer.clearLayers();
    el("condicoes").replaceChildren();
    if(!dentro(recorte.geometry,p.lng,p.lat)){
      const nomesFora=carregadas.filter(l=>l.getBounds().contains(p)&&dentro(l.feature.geometry,p.lng,p.lat)).map(l=>l.feature.properties.nome);
      el("ponto").textContent=nomesFora.length?[...new Set(nomesFora)].join(" · "):"Escolha um ponto dentro da área analisada para consultar a previsão.";
      return;
    }
    L.circleMarker(p,{radius:6,color:"#18362b",weight:1.4,fill:false,interactive:false}).addTo(selecaoLayer);
    const pts=data.tempo?.pontos||[];
    const prox=pts.reduce((a,b)=>!a||Math.hypot(b[0]-p.lat,b[1]-p.lng)<Math.hypot(a[0]-p.lat,a[1]-p.lng)?b:a,null);
    const territorial=[...niveis,...carregadas.filter(l=>l.getBounds().contains(p)).map(l=>l.feature)].filter(x=>dentro(x.geometry,p.lng,p.lat)).map(x=>x.properties.nome);
    const coordenadas=p.lat.toFixed(3)+"°, "+p.lng.toFixed(3)+"°";
    const cabe=territorial.length?coordenadas+" · "+[...new Set(territorial)].join(" · "):coordenadas;
    if(!prox){el("ponto").textContent=cabe+" · Previsão indisponível.";return;}
    const dist=Math.round(Math.hypot(prox[0]-p.lat,prox[1]-p.lng)*111);
    const k=el("escala-tempo").value==="dia"?(datasPrevisao()[valoresHora()]?.[1]?.[0]??0):valoresHora(),v=prox[4][k];
    el("ponto").textContent=cabe+" · "+hora(data.tempo.inicio+3600*k)+" · grade a "+dist+" km";
    if(!v)return;
    const campos=[...camposTempo(v),["Chuva recente · 24 h",valorTxt(prox[2],"mm")],["Chuva recente · 7 dias",valorTxt(prox[3],"mm")],["Dias sem chuva · INPE",diasSecos(p)]];
    for(const [nome,valor] of campos){
      const dt=document.createElement("dt"),dd=document.createElement("dd");
      dt.textContent=nome;dd.textContent=valor;el("condicoes").append(dt,dd);
    }
  }
  const gradeCache=new Map(), setasLayer=L.layerGroup().addTo(mapa);
  let amostrador=null;
  function mostrarSetas(){
    setasLayer.clearLayers();
    if(amostrador)Meteo.setas(mapa,setasLayer,Geo.polygons(recorte.geometry),amostrador);
  }
  mapa.on("moveend",mostrarSetas);
  function fundo(){
    amostrador=null;mostrarSetas();
    climaLayer.clearLayers();
    const escolha=el("fundo").value,legenda=el("legenda"),rodape=el("camada-status");
    legenda.replaceChildren(...(evoluindo?[badge("Focos do dia","#bd5c24"),badge("Área acrescentada no dia","#f1af28"),badge("Área de dias anteriores","#526362"),badge("UC federal",pal[1]),badge("Terra indígena",pal[2])]:nomes.map((n,i)=>badge(n,pal[i]))));
    el("risco-controle").hidden=escolha!=="risco";
    el("tempo-controle").hidden=!/^\d$/.test(escolha);
    el("escala-controle").hidden=el("tempo-controle").hidden;
    rodape.textContent="";
    relevo.setOpacity(escolha ? .25 : .49);
    if(escolha==="risco"){
      const r=data.risco?.[el("validade").value];
      if(!r?.imagem){rodape.textContent="Mapa de risco indisponível para esta opção.";return;}
      L.imageOverlay(r.imagem,r.limites,{pane:"meteo",opacity:.63,interactive:false}).addTo(climaLayer);
      legenda.append(...["Mínimo","Baixo","Médio","Alto","Crítico"].map((x,i)=>badge(x,coresRisco[i])));
      rodape.textContent="Risco de fogo · INPE · validade "+r.data+(r.hora?" · "+r.hora+" UTC":"")+".";
      return;
    }
    if(!escolha) return;
    const tempo=data.tempo,escala=escalas[escolha];
    if(!tempo?.pontos?.length){rodape.textContent="Previsão meteorológica indisponível.";return;}
    const k=valoresHora(),diaria=/^\d$/.test(escolha)&&el("escala-tempo").value==="dia";
    const grupo=diaria?datasPrevisao()[k]:null;
    const grade=diaria&&escolha==="0"?escalas.chuva24:escala;
    const [un,lim,cores]=grade;
    const horas=Date.now()/1000;
    const passou=k+tempo.inicio/3600<horas/3600-1;
    legenda.append(...lim.map((n,i)=>badge(n+" "+un,cores[i+1])));
    const chave=[tempo.atualizado,escolha,k,diaria].join(":");
    if(!gradeCache.has(chave)){
      if(gradeCache.size>=12)gradeCache.delete(gradeCache.keys().next().value);
      gradeCache.set(chave,Meteo.raster(tempo.pontos,escolha,grupo?grupo[1]:k,Geo.polygons(recorte.geometry),grade));
    }
    const camada=gradeCache.get(chave);
    L.imageOverlay(camada.url,camada.bounds,{pane:"meteo",opacity:.77,interactive:false}).addTo(climaLayer);
    if(escolha==="3"||escolha==="5"){amostrador=camada.sample;mostrarSetas();}
    const descricao=escolha.startsWith("chuva")?"Chuva recente do modelo até "+hora(tempo.inicio):
      grupo?"Previsão de "+ptDia(grupo[0])+" · "+grupo[1].length+" h de dados":"Previsão válida em "+hora(tempo.inicio+3600*k)+(passou?" · horário já passado":"");
    rodape.textContent=descricao+" · Open-Meteo · interpolação da grade de 0,5°."+
      (escolha==="5"?" A cor indica a rajada máxima. A seta indica a direção do vento.":"");
  }

  const sectorLayer=L.layerGroup().addTo(mapa);
  const perimetros=L.layerGroup().addTo(mapa);
  const AO=Geo.polygons(recorte.geometry);
  const areaTotal=Geo.equalArea(AO);
  const datas=new Intl.DateTimeFormat("fr-CA",{timeZone:"America/Belem"});
  const ptDia=d=>d?d.split("-").reverse().join("/"):"—";
  const diaLocal=t=>datas.format(new Date(t*1000));
  const statusSetor=t=>el("setor-status").textContent=t;
  const corTotal="#19362c";
  el("legenda-graficos").replaceChildren(badge("Total",corTotal),...[1,2,3,0].map(i=>badge(nomes[i],pal[i])));
  const national=[limitesNacionais,agua];
  let evoluindo=false, cursor=0,timer=null,trabalho=null, setor=null,setores=[];
  let totalEventos=[],datasFocos=[],listaDias=[],resultados=new Map(),concluido=true,falhaSetor=0;
  let exibido=-1,pedidoMapa=0;
  const mapas=new Map(),pontosArquivo=new Map(); let contagensArquivo={},classesArquivo={};
  window.GEOMETRIAS_FOGO=Object.create(null);
  function cachear(cache,chave,carregar){
    if(!cache.has(chave))cache.set(chave,Promise.resolve().then(carregar).catch(e=>{cache.delete(chave);throw e;}));
    return cache.get(chave);
  }
  function geometriaDia(i){
    return cachear(mapas,i,async()=>{
      const p=await json("perimetros/"+totalEventos[i].dia+".json");
      return L.geoJSON(Geo.geometry(p.flat()),{pane:"perimetros",interactive:false,smoothFactor:0,
        style:{stroke:false,fillColor:"#526362",fillOpacity:.74}});
    });
  }
  function pontosDia(dia){
    if(dia<=datasFocos.at(-1))return cachear(pontosArquivo,dia,()=>json("focos/"+dia+".json"));
    return Promise.resolve((data.focos?.pontos||[]).filter(p=>diaLocal(p[0])===dia));
  }
  function desenharPontos(pontos,historicos){
    focoLayer.clearLayers();
    const cla=el("classe").value;
    const filtro=pontos.filter(p=>(!setor||Geo.contains(setor,p[2],p[1]))&&(historicos||!cla||p[5]===Number(cla)));
    let ultimo=0;
    for(const p of filtro){
      const [t,y,x,sat]=p;
      const classe=historicos?p[4]:p[5],frp=p[6];
      ultimo=Math.max(ultimo,t);
      const marker=L.circleMarker([y,x],{pane:"focos",radius:historicos?2.6:4,
        color:historicos?"#703a17":"#fff",weight:historicos?.4:.75,fillColor:historicos?"#bd5c24":(pal[classe]||"#a43b2b"),fillOpacity:.91});
      const item=document.createElement("div"),titulo=document.createElement("strong");
      titulo.textContent=hora(t)+" · "+sat;
      item.append(titulo,document.createElement("br"),document.createTextNode(
        historicos?"Detecção do Programa Queimadas/INPE":(nomes[classe]||"Foco de calor")+
          (Number.isFinite(frp)?" · FRP "+num.format(frp)+" MW":"")));
      marker.bindPopup(item).on("click",e=>{if(!evoluindo)mostrarPonto(e.latlng);}).addTo(focoLayer);
    }
    el("ultima").textContent=ultimo?hora(ultimo):"—";
    return filtro.length;
  }
  function atualizaFocos(){
    if(evoluindo)return;
    const f=data.focos, h=Number(el("janela").value), agora=Date.now()/1000,inicio=agora-h*3600;
    const n=desenharPontos((f?.pontos||[]).filter(p=>p[0]>=inicio&&p[0]<=agora+300),false);
    const lote=f?.lote?Date.parse(f.lote):0,idade=Date.now()-lote;
    const atraso=lote&&idade>45*60000, inconsistente=lote&&idade<-15*60000;
    let incompleta=false;
    for(let d=Math.floor(inicio/86400);d<=Math.floor(agora/86400);d++){
      if(!f?.dias_utc?.includes(new Date(d*86400000).toISOString().slice(0,10)))incompleta=true;
    }
    el("total").textContent=f&&((!atraso&&!inconsistente&&!incompleta)||n)?num.format(n):"—";
    el("periodo-total").textContent="focos na seleção · "+h+" h";
    el("atualizado").textContent=f?.atualizado?fmt.format(new Date(f.atualizado)):"—";
    const status=el("status");
    status.classList.toggle("alerta",!f||atraso||incompleta||inconsistente);
    status.textContent=!f?"Fonte de focos indisponível. Consulte a evolução histórica.":inconsistente?
      "O lote contém um horário posterior ao relógio deste dispositivo.":atraso?
      "Feed de focos atrasado. Último lote em "+fmt.format(new Date(lote))+". A janela pode estar incompleta.":incompleta?
      "Cobertura parcial nesta janela. Último lote em "+fmt.format(new Date(lote))+".":"INPE · último lote em "+fmt.format(new Date(lote))+" · horários de Santarém.";
  }
  async function mapaHistorico(){
    const id=++pedidoMapa,dia=listaDias[cursor];
    if(!dia)return;
    const ate=Math.min(cursor,totalEventos.length-1);
    el("status").classList.remove("alerta");
    el("status").textContent="Carregando mapa de "+ptDia(dia)+"…";
    try{
      const pontos=await pontosDia(dia);
      const camadas=[];
      for(let i=Math.max(0,exibido);i<=ate;i+=8){
        const ids=Array.from({length:Math.min(8,ate-i+1)},(_,j)=>i+j);
        camadas.push(...await Promise.all(ids.map(async j=>[j,await geometriaDia(j)])));
        if(id!==pedidoMapa)return;
      }
      if(id!==pedidoMapa)return;
      for(let j=exibido;j>ate;j--)perimetros.removeLayer(await mapas.get(j));
      if(exibido>=0&&mapas.has(exibido))(await mapas.get(exibido)).setStyle({fillColor:"#526362",fillOpacity:.74});
      if(id!==pedidoMapa)return;
      for(const [j,l] of camadas){
        if(j>=exibido)l.addTo(perimetros);
      }
      if(ate>=0){
        const l=await geometriaDia(ate);
        l.setStyle({fillColor:cursor===ate?"#f1af28":"#526362",fillOpacity:cursor===ate?.96:.74}).bringToFront();
      }
      exibido=ate;
      const n=desenharPontos(pontos,true);
      el("total").textContent=dia<=datasFocos.at(-1)||n?num.format(n):"—";
      el("periodo-total").textContent="focos do dia na seleção";
      el("status").textContent=dia>totalEventos.at(-1)?.dia?
        "Eventos até "+ptDia(totalEventos.at(-1)?.dia)+". Os pontos posteriores dependem dos lotes recentes disponíveis.":
        "Evolução diária · "+ptDia(dia)+" · horários de Santarém.";
    }catch(e){if(id===pedidoMapa){el("status").textContent="Falha ao carregar as camadas deste dia.";console.warn(e);}}
  }
  function diasDoPainel(){
    const todos=[...datasFocos,...totalEventos.map(d=>d.dia),...Object.keys(historico),...Object.keys(data.focos?.serie||{})];
    if(!todos.length)return [];
    todos.sort();
    const dias=[];
    for(let t=Date.parse(todos[0]);t<=Date.parse(todos.at(-1));t+=86400000)dias.push(new Date(t).toISOString().slice(0,10));
    return dias;
  }
  function consolidar(){
    const recentes=new Map();
    for(const [t,y,x,,,c] of data.focos?.pontos||[]){
      if(setor&&!Geo.contains(setor,x,y))continue;
      const d=diaLocal(t);
      if(d<=datasFocos.at(-1))continue;
      if(!recentes.has(d))recentes.set(d,[0,0,0,0]);
      if(Number.isInteger(c))recentes.get(d)[c]++;
    }
    const focos={...historico,...data.focos?.serie,...contagensArquivo};
    return listaDias.map((dia,i)=>{
      const v=setor?resultados.get(dia):totalEventos[i];
      const fc=setor?(v?.focosClasse??recentes.get(dia)):(classesArquivo[dia]??recentes.get(dia));
      const n=setor?(v?.focos??(fc?fc.reduce((a,b)=>a+b,0):null)):(focos[dia]??null);
      return {dia,focos:n,focosClasse:fc,eventos:v?.eventos??null,area:v?.area??null,
        eventosClasse:v?.eventosClasse,areaClasse:v?.areaClasse};
    });
  }
  function renderGraficos(){
    const serie=consolidar(),i=evoluindo?cursor:serie.length-1;
    for(const [campo,unidade] of [["focos"," focos"],["eventos"," eventos"],["area"," km²"]]){
      Graficos.render(el("grafico-"+campo),serie,campo,i,corTotal,pal);
      const ponto=evoluindo?serie[i]:serie.findLast(d=>Number.isFinite(d[campo]));
      const linha=el("valores-"+campo);
      linha.replaceChildren();
      el("valor-"+campo).textContent=Number.isFinite(ponto?.[campo])?num.format(ponto[campo])+unidade+" · "+ptDia(ponto.dia):
        (setor&&!concluido?"Calculando…":"Sem dados para esta data");
      if(ponto?.[campo+"Classe"])for(const c of [1,2,3,0]){
        const item=badge(nomes[c]+" "+num.format(ponto[campo+"Classe"][c]),pal[c]);
        linha.append(item);
      }
    }
    const corte=ptDia(totalEventos.at(-1)?.dia);
    const nome=el("setor").selectedOptions[0]?.textContent||"Toda a área";
    el("series-status").textContent=nome+" · "+(setor&&!concluido?"Calculando as séries da seleção… ":falhaSetor?"Série da seleção incompleta. ":"")+
      "Eventos reconstruídos até "+corte+".";
  }
  function definirDia(n){
    cursor=Math.max(0,Math.min(n,listaDias.length-1));
    el("dia").value=cursor;el("data-dia").textContent=ptDia(listaDias[cursor]);
    renderGraficos();return mapaHistorico();
  }
  let geracao=0;
  function pausar(){clearTimeout(timer);timer=null;geracao++;el("play").textContent="Reproduzir";}
  el("play").onclick=()=>{
    if(timer!==null){pausar();return;}
    if(!listaDias.length)return;
    const g=++geracao;
    el("play").textContent="Pausar";
    async function avancar(n){
      if(g!==geracao)return;
      await definirDia(n);
      if(g!==geracao)return;
      if(cursor>=listaDias.length-1){pausar();return;}
      timer=setTimeout(()=>avancar(n+1),550);
    }
    const n=cursor>=listaDias.length-1?0:cursor;
    timer=setTimeout(()=>avancar(n),0);
  };
  el("dia").oninput=e=>{pausar();definirDia(Number(e.target.value));};
  el("dia-anterior").onclick=()=>{pausar();definirDia(cursor-1);};
  el("dia-seguinte").onclick=()=>{pausar();definirDia(cursor+1);};
  function mudarModo(v){
    evoluindo=v;pausar();pedidoMapa++;
    for(const [id,on] of [["modo-atual",!v],["modo-evolucao",v]]){
      el(id).classList.toggle("ativo",on);el(id).setAttribute("aria-pressed",on);
    }
    el("janela").closest("label").hidden=v;el("classe").closest("label").hidden=v;
    el("fundo").closest("label").hidden=v;el("consulta").hidden=v;el("linha-do-tempo").hidden=!v;
    if(v)el("fundo").value="";
    fundo();
    if(v)definirDia(cursor);
    else{perimetros.clearLayers();exibido=-1;atualizaFocos();renderGraficos();}
  }
  el("modo-atual").onclick=()=>mudarModo(false);
  el("modo-evolucao").onclick=()=>mudarModo(true);
  el("abrir-metodos").onclick=()=>{
    const aba=el("metodos");
    aba.hidden=!aba.hidden;el("abrir-metodos").setAttribute("aria-expanded",String(!aba.hidden));
    if(!aba.hidden){aba.scrollIntoView({behavior:"smooth"});aba.focus({preventScroll:true});}
  };
  function analisar(){
    trabalho?.terminate();
    resultados=new Map();concluido=!setor;falhaSetor=0;
    if(setor&&listaDias.length){
      trabalho=new Worker("analise-setor.js");
      trabalho.onmessage=({data})=>{
        for(const d of data.serie||[])resultados.set(d.dia,d);
        falhaSetor=data.falhas||0;concluido=Boolean(data.fim);renderGraficos();
      };
      trabalho.onerror=()=>{falhaSetor=1;concluido=true;renderGraficos();};
      trabalho.postMessage({dias:listaDias,maxEvento:totalEventos.at(-1)?.dia,maxFocos:datasFocos.at(-1),setor});
    }
    renderGraficos();
  }
  function preencherSetores(){
    el("setor").replaceChildren(new Option("Toda a área",""));
    if(setores.length>1)el("setor").append(new Option("Todos os setores importados","todos"));
    setores.forEach((s,i)=>el("setor").append(new Option(s.nome,String(i))));
    el("limpar-setores").hidden=!setores.length;
  }
  function selecionar(){
    const k=el("setor").value;
    setor=k==="todos"?polygonClipping.union(...setores.map(s=>s.p)):k===""?null:setores[Number(k)].p;
    sectorLayer.clearLayers();
    setores.forEach((item,i)=>{
      const ativo=k==="todos"||String(i)===k;
      const camada=L.geoJSON(Geo.geometry(item.p),{pane:"setores",smoothFactor:0,interactive:true,
        style:{color:ativo?"#14599a":"#3d719c",weight:ativo?3:1.7,fillColor:"#69b7ff",fillOpacity:ativo?.17:.065}});
      const rotulo=document.createElement("span");
      rotulo.textContent=item.nome;
      camada.bindTooltip(rotulo,{sticky:true}).on("click",e=>{
        L.DomEvent.stopPropagation(e.originalEvent);
        el("setor").value=String(i);selecionar();
      }).addTo(sectorLayer);
    });
    if(setor)mapa.fitBounds(L.geoJSON(Geo.geometry(setor)).getBounds(),{padding:[25,25],maxZoom:11});
    else verRecorte();
    el("area-selecao").textContent=num.format(setor?Geo.equalArea(setor):areaTotal);
    analisar();
    if(evoluindo)mapaHistorico();else atualizaFocos();
  }
  el("setor").onchange=selecionar;
  el("voltar").onclick=()=>{el("setor").value="";selecionar();};
  el("upload").onchange=async e=>{
    const arquivo=e.target.files[0];
    if(!arquivo)return;
    try{
      statusSetor("Importando setores neste navegador…");
      const novo=await Setores.abrir(arquivo,AO);
      setores=novo.setores;preencherSetores();el("setor").value=setores.length===1?"0":"todos";selecionar();
      const mensagem=setores.length+" setor(es) importado(s) neste navegador."+(novo.ignorados?" "+novo.ignorados+" feição(ões) fora do recorte.":"");
      try{await Setores.armazenamento(true,setores);statusSetor(mensagem);}
      catch{statusSetor(mensagem+" O navegador não pôde guardar os setores para outra sessão.");}
    }catch(erro){statusSetor(erro.message);}
    finally{e.target.value="";}
  };
  el("limpar-setores").onclick=async()=>{
    setores=[];preencherSetores();selecionar();
    try{await Setores.armazenamento(true,[]);statusSetor("Setores locais removidos.");}
    catch{statusSetor("Setores retirados desta sessão. O navegador não permitiu apagar a cópia local.");}
  };
  async function atualizar(){
    const tentativa=++contagemPedido;
    const primeiro=!Object.keys(data).length;
    try{
      const r=await fetch("api/situacao",{cache:"no-cache"});
      const atual=r.ok&&r.headers.get("content-type")?.includes("application/json")?await r.json():
        primeiro?await json("snapshot.json"):null;
      if(tentativa!==contagemPedido)return;
      if(atual){
        const horaAnterior=data.tempo?.inicio;
        data=atual;
        if(data.tempo?.inicio!==horaAnterior||!el("hora").options.length){
          opcoesPrevisao();
        }
      }
      const anteriores=listaDias.length;
      listaDias=diasDoPainel();
      el("dia").max=Math.max(0,listaDias.length-1);
      if(!anteriores){cursor=Math.max(0,listaDias.length-1);el("dia").value=cursor; if(setor)analisar();}
      atualizaFocos();fundo();renderGraficos();
      if(evoluindo&&cursor>=datasFocos.length)mapaHistorico();
      if(selecionado)mostrarPonto(selecionado);
    }catch(e){
      el("status").classList.add("alerta");el("status").textContent="Falha de atualização. Dados anteriores em exibição, se disponíveis.";
      console.warn(e);
    }
  }
  mapa.on("click",e=>{
    if(!evoluindo)mostrarPonto(e.latlng);
    const p=e.latlng;
    const fs=[...niveis,...carregadas.filter(l=>l.getBounds().contains(p)).map(l=>l.feature)];
    const nomes=[...new Set(fs.filter(f=>dentro(f.geometry,p.lng,p.lat)).map(f=>f.properties.nome))];
    if(nomes.length){
      const out=document.createElement("div");
      nomes.forEach(n=>{const linha=document.createElement("div");linha.textContent=n;out.append(linha);});
      L.popup().setLatLng(p).setContent(out).openOn(mapa);
    }
  });
  ["janela","classe"].forEach(id=>el(id).onchange=atualizaFocos);
  el("escala-tempo").onchange=()=>{opcoesPrevisao();fundo();if(selecionado)mostrarPonto(selecionado);};
  ["fundo","validade","hora"].forEach(id=>el(id).onchange=()=>{fundo();if(selecionado)mostrarPonto(selecionado);});
  el("area-selecao").textContent=num.format(areaTotal);
  Promise.allSettled(national).then(r=>r.forEach(x=>{if(x.status==="rejected")console.warn(x.reason);}));
  await Promise.allSettled([
    json("historico-focos.json").then(s=>historico=s),
    json("focos-contagens.json").then(s=>contagensArquivo=s),
    json("focos-classes.json").then(s=>classesArquivo=s),
    json("eventos-diarios.json").then(s=>totalEventos=s),
    json("focos-dias.json").then(s=>datasFocos=s),
    Setores.armazenamento(false).then(s=>{setores=s||[];preencherSetores();selecionar();})
  ]);
  await atualizar();
  setInterval(atualizar,5*60*1000);
})().catch(erro=>{
  const e=document.getElementById("status");
  e.textContent="Falha ao iniciar o painel. Recarregue a página ou consulte a evolução histórica.";
  e.classList.add("alerta");console.error(erro);
});








