// Executa o JavaScript da tela de selecao de paginas (T-006.4, CA-006.3)
// contra um DOM minimo, em Node, e devolve o estado resultante em JSON.
//
// Este arquivo NAO contem assercao nem copia do script da tela: ele recebe no
// payload o `<script>` recortado do HTML que o proprio app renderizou, executa
// os passos pedidos e imprime um retrato do DOM depois de cada um. Quem afirma
// o que e certo e o teste em Python (`tests/integration/test_select_pages_js.py`),
// que e tambem quem renderiza a tela — assim o harness nunca testa uma copia
// desatualizada do codigo de producao.
//
// Uso: node select_pages_driver.mjs <payload.json>
//
// payload: { "script": "<js da tela>",
//            "pages": [{"url": "...", "checked": true|false}, ...],
//            "steps": [ {"op": "check"|"uncheck", "index": n}
//                     | {"op": "select_all"|"clear_all"}
//                     | {"op": "search", "term": "..."} ] }
//
// saida: { "snapshots": [retrato, ...] }  — um retrato depois da carga da
//        pagina e um depois de cada passo.

import { readFileSync } from "node:fs";

// `textContent` do DOM real guarda string: `no.textContent = 5` le de volta
// "5". O harness coage igual, para nao deixar o teste afirmar um tipo que o
// navegador nunca entrega.
function comTexto(no, inicial) {
  let valor = String(inicial);
  Object.defineProperty(no, "textContent", {
    get: () => valor,
    set: (novo) => {
      valor = String(novo);
    },
    enumerable: true,
  });
  return no;
}

function montarDom(pages) {
  const ouvintes = new Map();

  const caixas = pages.map((page, indice) => ({
    checked: page.checked,
    disabled: false,
    value: page.url,
    addEventListener(evento, fn) {
      ouvintes.set(`caixa${indice}:${evento}`, fn);
    },
  }));

  const itens = pages.map((page, indice) => ({
    hidden: false,
    dataset: { url: page.url.toLowerCase() },
    querySelector: (seletor) => (seletor === ".url-checkbox" ? caixas[indice] : null),
  }));

  const nos = {
    "selected-count": comTexto({}, ""),
    "discovered-count": comTexto({}, String(pages.length)),
    "visible-note": comTexto({ hidden: true }, ""),
    search: {
      value: "",
      addEventListener(evento, fn) {
        ouvintes.set(`search:${evento}`, fn);
      },
    },
    "select-all": {
      addEventListener(evento, fn) {
        ouvintes.set(`select-all:${evento}`, fn);
      },
    },
    "clear-all": {
      addEventListener(evento, fn) {
        ouvintes.set(`clear-all:${evento}`, fn);
      },
    },
  };

  globalThis.document = {
    getElementById: (id) => {
      if (!(id in nos)) {
        throw new Error(`o script pediu #${id}, que a tela nao tem`);
      }
      return nos[id];
    },
    querySelectorAll: (seletor) => {
      if (seletor === ".url-checkbox") return caixas;
      if (seletor === "#url-list li") return itens;
      throw new Error(`seletor nao previsto pelo harness: ${seletor}`);
    },
  };

  return { caixas, itens, nos, ouvintes };
}

function disparar(dom, chave) {
  const fn = dom.ouvintes.get(chave);
  if (!fn) throw new Error(`o script nao registrou ouvinte para ${chave}`);
  fn({});
}

function aplicar(dom, step) {
  switch (step.op) {
    case "check":
    case "uncheck": {
      const caixa = dom.caixas[step.index];
      if (caixa === undefined) throw new Error(`indice fora da lista: ${step.index}`);
      // Caixa desabilitada nao recebe clique no navegador: o harness tambem
      // nao a mexe, senao provaria um comportamento que o usuario nao tem.
      if (caixa.disabled) break;
      caixa.checked = step.op === "check";
      disparar(dom, `caixa${step.index}:change`);
      break;
    }
    case "select_all":
      disparar(dom, "select-all:click");
      break;
    case "clear_all":
      disparar(dom, "clear-all:click");
      break;
    case "search":
      dom.nos.search.value = step.term;
      disparar(dom, "search:input");
      break;
    default:
      throw new Error(`passo desconhecido: ${step.op}`);
  }
}

function retrato(dom) {
  return {
    contador: dom.nos["selected-count"].textContent,
    marcadas: dom.caixas.map((caixa) => caixa.checked),
    desabilitadas: dom.caixas.map((caixa) => caixa.disabled),
    ocultas: dom.itens.map((item) => item.hidden),
    aviso: {
      hidden: dom.nos["visible-note"].hidden,
      text: dom.nos["visible-note"].textContent,
    },
    // O que o navegador de fato envia no POST: marcada e habilitada.
    enviadas: dom.caixas.filter((c) => c.checked && !c.disabled).map((c) => c.value),
  };
}

const payload = JSON.parse(readFileSync(process.argv[2], "utf8"));
const dom = montarDom(payload.pages);
new Function(payload.script)();

const snapshots = [retrato(dom)];
for (const step of payload.steps ?? []) {
  aplicar(dom, step);
  snapshots.push(retrato(dom));
}

process.stdout.write(JSON.stringify({ snapshots }));
