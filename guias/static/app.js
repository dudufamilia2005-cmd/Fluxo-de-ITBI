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
  if (e.target.dataset.confirma && !confirm(e.target.dataset.confirma)) {
    e.preventDefault();
    return;
  }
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

// Pontuação enquanto se digita. O servidor formata de novo (guias/formatos.py): isto
// é só para a pessoa ver o número já no formato certo.
const milhar = (d) => d.replace(/\B(?=(\d{3})+$)/g, ".");
const encaixa = (c, molde) => {
  let i = 0, saida = "";
  for (const m of molde) {
    if (i >= c.length) break;
    saida += m === "0" ? c[i++] : m;
  }
  return saida;
};
const mascaras = {
  cnpj: (v) => encaixa(v.toUpperCase().replace(/[^0-9A-Z]/g, ""), "00.000.000/0000-00"),
  cns: (v) => encaixa(v.replace(/\D/g, ""), "00.000-0"),
  numero: (v) => milhar(v.replace(/\D/g, "").replace(/^0+/, "")),
  valor: (v) => {
    const [inteiro, ...resto] = v.replace(/[^\d,]/g, "").split(",");
    const reais = milhar(inteiro.replace(/^0+(?=\d)/, ""));
    return resto.length ? `${reais || "0"},${resto.join("").slice(0, 2)}` : reais;
  },
};
// Só ao sair do campo: no meio da digitação não dá para saber se vem mais.
const aoSair = {
  valor: (v) => {
    if (!v) return v;
    const [inteiro, centavos = ""] = v.split(",");
    return `${inteiro},${centavos.padEnd(2, "0")}`;
  },
  inscricao: (v) => /^[1-9]\d*$/.test(v) ? milhar(v) : v,
};
document.addEventListener("input", (e) => {
  const mascara = mascaras[e.target.dataset?.mascara];
  if (!mascara || e.isComposing) return;
  const campo = e.target;
  let valor = campo.value;
  // Colado de uma planilha: em "250000.50" o ponto é a vírgula dos centavos.
  if (campo.dataset.mascara === "valor" && e.inputType === "insertFromPaste") {
    valor = valor.trim().replace(/^([^.,]*)\.(\d{1,2})$/, "$1,$2");
  }
  // Colado "26.714 e 26.715": fica o primeiro, em vez de emendar os dois num só.
  if (campo.dataset.mascara === "numero" && e.inputType === "insertFromPaste") {
    valor = valor.match(/\d[\d.]*/)?.[0] ?? "";
  }
  const novo = mascara(valor);
  if (novo === campo.value) return;
  // O cursor fica depois do mesmo algarismo, e não vai para o fim.
  const conta = (t) => t.replace(/[^0-9A-Za-z,]/g, "").length;
  const antes = conta(campo.value.slice(0, campo.selectionStart));
  let posicao = 0;
  while (posicao < novo.length && conta(novo.slice(0, posicao)) < antes) posicao++;
  campo.value = novo;
  campo.setSelectionRange(posicao, posicao);
});
document.addEventListener("focusout", (e) => {
  const ajusta = aoSair[e.target.dataset?.mascara];
  if (ajusta) e.target.value = ajusta(e.target.value);
});

// Pesquisa nas listas de Usuários, sem ir ao servidor: tudo já está na página. Não
// liga para acento nem maiúscula, e acha o CNPJ com ou sem a pontuação.
const simples = (t) => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const semPontos = (t) => t.replace(/[.\/-]/g, "");
document.querySelectorAll("[data-filtra]").forEach((campo) => {
  const itens = [...document.querySelectorAll(campo.dataset.filtra)]
    .filter((i) => i.dataset.busca !== undefined);
  const quadro = campo.closest("[data-pesquisa]");
  const nada = quadro.querySelector(".nada");
  const situacao = quadro.querySelector("select[data-situacao]");
  const filtra = () => {
    const termos = simples(campo.value).split(/\s+/).filter(Boolean);
    let vistos = 0;
    for (const item of itens) {
      const texto = simples(item.dataset.busca);
      const achou = (!situacao?.value || item.dataset.situacao === situacao.value) &&
        termos.every((t) => texto.includes(t) ||
          (/\d/.test(t) && semPontos(texto).includes(semPontos(t))));
      item.hidden = !achou;
      vistos += achou;
    }
    nada.hidden = vistos > 0 || !(termos.length || situacao?.value);
  };
  campo.addEventListener("input", filtra);
  situacao?.addEventListener("change", filtra);
  campo.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    // Sobrou uma instituição só: Enter a abre.
    const links = itens.filter((i) => !i.hidden).map((i) => i.querySelector("a[href]"));
    if (links.length === 1) links[0]?.click();
  });
  campo.closest("details")?.addEventListener("toggle", (e) => {
    if (e.target.open) campo.focus();
  });
  filtra(); // o navegador pode devolver o texto ao voltar para a página
});
