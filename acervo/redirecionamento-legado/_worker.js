const painel = "https://painel-oeste.dias93thiago.workers.dev";

export default {
  fetch(request) {
    const headers = {"Cache-Control": "no-store"};
    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response(null, {status: 405, headers: {...headers, Allow: "GET, HEAD"}});
    }
    const antiga = new URL(request.url);
    const destino = new URL(antiga.pathname === "/metodo" || antiga.pathname === "/metodo.html"
      ? "/metodo" : "/", painel);
    if (destino.pathname === "/" && antiga.searchParams.get("visao") === "evolucao")
      destino.searchParams.set("visao", "evolucao");
    return new Response(null, {status: 302, headers: {...headers, Location: destino.href}});
  }
};
