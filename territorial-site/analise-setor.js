"use strict";
importScripts("vendor/poligonos.js","vendor/proj4.js","geo.js");
self.onmessage=async ({data:{dias,maxEvento,maxFocos,setor}})=>{
  const bbox=Geo.box(setor),ids=new Set(),territorios=Array.from({length:4},()=>new Set());
  const areas=[0,0,0,0];
  let falhas=0,eventosIncompletos=false;
  const recortar=p=>{
    const candidatos=p.filter(poly=>Geo.intersects(bbox,Geo.box([poly])));
    return candidatos.length?polygonClipping.intersection(candidatos,setor):[];
  };
  for(let start=0;start<dias.length;start+=6){
    const lote=await Promise.all(dias.slice(start,start+6).map(async dia=>{
      const [evento,foco]=await Promise.allSettled([
        dia<=maxEvento?Geo.json("evolucao/"+dia+".json"):null,
        dia<=maxFocos?Geo.json("focos/"+dia+".json"):null
      ]);
      return {dia,evento,foco};
    }));
    const serie=[];
    for(const {dia,evento,foco} of lote){
      if(evento.status==="rejected"){falhas++;eventosIncompletos=true;}
      if(foco.status==="rejected")falhas++;
      const focosClasse=[0,0,0,0];
      const pontos=foco.value,v=evento.value;
      let focos=null;
      if(Array.isArray(pontos)){
        focos=0;
        for(const [,y,x,,c] of pontos)if(x>=bbox[0]&&x<=bbox[2]&&y>=bbox[1]&&y<=bbox[3]&&Geo.contains(setor,x,y)){
          focos++;if(Number.isInteger(c))focosClasse[c]++;
        }
      }
      if(v&&!eventosIncompletos){
        for(const {id,c,p} of v.eventos){
          if(!territorios[c].has(id)&&p.some(g=>Geo.equalArea(recortar(g))>1e-10)){
            territorios[c].add(id);ids.add(id);
          }
        }
        v.novo.forEach((poligonos,c)=>{
          for(const p of poligonos)areas[c]+=Geo.equalArea(recortar(p));
        });
      }
      const ok=Boolean(v)&&!eventosIncompletos;
      serie.push({dia,focos,focosClasse:focos===null?null:focosClasse,eventos:ok?ids.size:null,area:ok?areas.reduce((a,b)=>a+b,0):null,
        eventosClasse:ok?territorios.map(s=>s.size):null,areaClasse:ok?[...areas]:null});
    }
    self.postMessage({serie,falhas});
  }
  self.postMessage({fim:true,falhas});
};
