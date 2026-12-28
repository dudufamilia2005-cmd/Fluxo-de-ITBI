// A lista se atualiza sozinha: é ela que substitui o "já está pronto?".
const lista = document.querySelector("[data-atualiza]");
if (lista) {
  setInterval(async () => {
    if (document.hidden || lista.contains(document.activeElement)) return;
    try {
      const resposta = await fetch(location.href);
      if (!resposta.ok) return;
      const pagina = new DOMParser().parseFromString(await resposta.text(), "text/html");
      const nova = pagina.getElementById("lista");
      if (nova) lista.replaceChildren(...nova.childNodes);
      else location.reload(); // a sessão venceu: mostra a tela de entrada
    } catch { /* sem rede agora; tenta de novo no próximo ciclo */ }
  }, 30000);
}

// Dois cliques em "Enviar" não podem virar duas guias.
document.addEventListener("submit", (e) => {
  if (e.target.method !== "post") return;
  if (e.target.dataset.enviado) e.preventDefault();
  e.target.dataset.enviado = "1";
});
addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-enviado]").forEach((f) => delete f.dataset.enviado);
});
