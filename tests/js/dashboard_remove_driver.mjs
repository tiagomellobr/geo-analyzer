// Executa o JavaScript da remocao em lote do dashboard (CA-001.11) contra um
// DOM minimo, em Node, e devolve o estado resultante em JSON.
//
// Este arquivo NAO contem assercao nem copia do script da tela: ele recebe no
// payload o `<script>` recortado do HTML que o proprio app renderizou, executa
// os passos pedidos e imprime um retrato do DOM depois de cada um. Quem afirma
// o que e certo e o teste em Python
// (`tests/integration/test_dashboard_remove_js.py`), que e tambem quem
// renderiza a tela — assim o harness nunca testa uma copia desatualizada do
// codigo de producao.
//
// Uso: node dashboard_remove_driver.mjs <payload.json>
//
// payload: { "script": "<js da tela>",
//            "pages": [{"id": "..."}, ...],
//            "steps": [ {"op": "check"|"uncheck", "index": n}
//                     | {"op": "check_all"|"uncheck_all"}
//                     | {"op": "submit", "confirm": true|false} ] }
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
    checked: false,
    value: page.id,
    addEventListener(evento, fn) {
      ouvintes.set(`caixa${indice}:${evento}`, fn);
    },
  }));

  const nos = {
    "remove-selected": { disabled: true },
    "remove-count": comTexto({}, ""),
    "check-all": {
      checked: false,
      indeterminate: false,
      addEventListener(evento, fn) {
        ouvintes.set(`check-all:${evento}`, fn);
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
      if (seletor === ".remove-page") return caixas;
      throw new Error(`seletor nao previsto pelo harness: ${seletor}`);
    },
  };

  // O navegador pergunta ao usuario; aqui a resposta vem do passo.
  globalThis.__respostaConfirm = true;
  globalThis.confirm = () => globalThis.__respostaConfirm;

  return { caixas, nos, ouvintes, envios: [] };
}

function disparar(dom, chave) {
  const fn = dom.ouvintes.get(chave);
  if (!fn) throw new Error(`o script nao registrou ouvinte para ${chave}`);
  fn({});
}

function aplicar(dom, step, confirmar) {
  switch (step.op) {
    case "check":
    case "uncheck": {
      const caixa = dom.caixas[step.index];
      if (caixa === undefined) throw new Error(`indice fora da lista: ${step.index}`);
      caixa.checked = step.op === "check";
      disparar(dom, `caixa${step.index}:change`);
      break;
    }
    case "check_all":
    case "uncheck_all":
      dom.nos["check-all"].checked = step.op === "check_all";
      disparar(dom, "check-all:change");
      break;
    case "submit": {
      // `onsubmit="return confirmarRemocao()"`: false cancela o envio.
      globalThis.__respostaConfirm = step.confirm !== false;
      const seguiu = confirmar();
      dom.envios.push({
        seguiu: seguiu !== false,
        // O que o navegador de fato manda no POST: as caixas marcadas.
        page_ids: dom.caixas.filter((caixa) => caixa.checked).map((caixa) => caixa.value),
      });
      break;
    }
    default:
      throw new Error(`passo desconhecido: ${step.op}`);
  }
}

function retrato(dom) {
  return {
    contador: dom.nos["remove-count"].textContent,
    botao_desabilitado: dom.nos["remove-selected"].disabled,
    marcadas: dom.caixas.map((caixa) => caixa.checked),
    marcar_todas: {
      checked: dom.nos["check-all"].checked,
      indeterminate: dom.nos["check-all"].indeterminate,
    },
    envios: dom.envios.map((envio) => ({ ...envio })),
  };
}

const payload = JSON.parse(readFileSync(process.argv[2], "utf8"));
const dom = montarDom(payload.pages);
// O script da tela declara `confirmarRemocao`, que o `onsubmit` do <form>
// chama. `new Function` isola o escopo, entao ele e devolvido aqui para que o
// passo "submit" possa chama-lo como o navegador chamaria.
const confirmar = new Function(`${payload.script}\nreturn confirmarRemocao;`)();

const snapshots = [retrato(dom)];
for (const step of payload.steps ?? []) {
  aplicar(dom, step, confirmar);
  snapshots.push(retrato(dom));
}

process.stdout.write(JSON.stringify({ snapshots }));
