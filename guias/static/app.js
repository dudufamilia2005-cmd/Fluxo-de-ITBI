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
  // Acima do limite a hospedagem recusa antes de o sistema poder explicar.
  const campos = [...e.target.querySelectorAll("[data-maximo-mb]")];
  const bytes = campos.flatMap((c) => [...c.files]).reduce((n, f) => n + f.size, 0);
  const maximo = Number(campos[0]?.dataset.maximoMb);
  e.target.querySelector(".erro.tamanho")?.remove();
  if (bytes > maximo * 1024 * 1024) {
    e.preventDefault();
    const aviso = document.createElement("p");
    aviso.className = "erro tamanho";
    aviso.setAttribute("role", "alert");
    aviso.textContent = `Os arquivos passam de ${maximo} MB. Reduza o PDF` +
      (campos.length > 1 ? " ou envie um de cada vez." : ".");
    e.target.append(aviso);
    return;
  }
  if (e.target.dataset.enviado) e.preventDefault();
  e.target.dataset.enviado = "1";
});
addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-enviado]").forEach((f) => delete f.dataset.enviado);
});
