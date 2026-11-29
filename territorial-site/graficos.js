"use strict";
const Graficos = (() => {
  const fmt=new Intl.NumberFormat("pt-BR",{maximumFractionDigits:1});
  function render(svg,serie,campo,cursor,corTotal,pal){
    svg.replaceChildren();
    const el=(tag,attrs,text)=>{
      const a=document.createElementNS("http://www.w3.org/2000/svg",tag);
      for(const [k,v] of Object.entries(attrs))a.setAttribute(k,v);
      if(text!==undefined)a.textContent=text;
      svg.append(a);
      return a;
    };
    const left=52,right=366,top=14,bottom=129;
    const max=Math.max(1,...serie.map(d=>d[campo]??0));
    const x=i=>left+i/Math.max(1,serie.length-1)*(right-left);
    const y=n=>bottom-n/max*(bottom-top);
    for(let i=0;i<=2;i++){
      const v=max*i/2;
      el("line",{x1:left,x2:right,y1:y(v),y2:y(v),class:"grid"});
      el("text",{x:left-7,y:y(v)+4,"text-anchor":"end"},fmt.format(v));
    }
    for(const [i,d] of serie.entries()){
      if(d.dia.endsWith("-01"))el("text",{x:x(i),y:149,"text-anchor":i===0?"start":"middle"},d.dia.slice(5,7)+"/"+d.dia.slice(2,4));
    }
    function linha(valor,cor,ate,opacidade,peso,tracejada){
      let trecho=[];
      function fechar(){
        if(!trecho.length)return;
        el("path",{d:"M"+trecho.join(" L"),fill:"none",stroke:cor,
          "stroke-opacity":opacidade,"stroke-width":peso,"stroke-dasharray":tracejada?"4 2":"none"});
        trecho=[];
      }
      for(let i=0;i<=ate;i++){
        const v=valor(serie[i]);
        if(Number.isFinite(v))trecho.push(x(i)+","+y(v));else fechar();
      }
      fechar();
    }
    const visiveis=[...[0,1,2,3].map(i=>({cor:pal[i],valor:d=>d[campo+"Classe"]?.[i],total:false})),
      {cor:corTotal,valor:d=>d[campo],total:true}];
    if(serie[cursor])el("line",{x1:x(cursor),x2:x(cursor),y1:top,y2:bottom,stroke:"#839188","stroke-dasharray":"4 3"});
    for(const {cor,valor,total} of visiveis){
      if(cursor<serie.length-1)linha(valor,cor,serie.length-1,.2,1.4,total);
      linha(valor,cor,cursor,1,total?2.1:1.65,total);
      const n=serie[cursor]?valor(serie[cursor]):null;
      if(Number.isFinite(n))el("circle",{cx:x(cursor),cy:y(n),r:total?3.6:2.8,fill:cor,stroke:"white","stroke-width":.75});
    }
  }
  return {render};
})();
