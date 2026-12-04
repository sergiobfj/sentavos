import type { CategoryType } from "./types";

const brl = new Intl.NumberFormat("pt-BR", {
  style: "currency",
  currency: "BRL",
});

export function formatMoney(value: number | null | undefined): string {
  return brl.format(value ?? 0);
}

export function formatDate(iso: string): string {
  // iso vem como YYYY-MM-DD; evita timezone construindo local
  const [y, m, d] = iso.split("-").map(Number);
  if (!y || !m || !d) return iso;
  return new Date(y, m - 1, d).toLocaleDateString("pt-BR", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

// Devolve null pra campo vazio ou valor que não dá pra ler com segurança, que
// os endpoints tratam como "sem valor". Regras do jeito brasileiro de digitar:
//   - com vírgula, ela é o decimal e os pontos são milhar: "1.234,56";
//   - só pontos em grupos de três é milhar: "1.500" é mil e quinhentos (antes
//     virava R$ 1,50 — o erro que a auditoria de dez/2026 achou);
//   - um ponto com 1 ou 2 dígitos depois é decimal de teclado numérico: "15.9";
//   - mais de 2 casas decimais é ambíguo ("1,234"): null, nunca adivinhar.
export function parseMoney(value: string): number | null {
  const raw = value.trim().replace(/^R\$/i, "").replace(/\s/g, "");
  if (raw === "") return null;
  const negativo = /^[-−]/.test(raw);
  const corpo = raw.replace(/^[-−]/, "");
  let normalizado: string;
  if (corpo.includes(",")) {
    const partes = corpo.split(",");
    if (partes.length !== 2) return null;
    const [inteiro, decimal] = partes;
    if (inteiro !== "" && !/^\d+$/.test(inteiro) && !/^\d{1,3}(\.\d{3})+$/.test(inteiro)) return null;
    normalizado = `${inteiro.replace(/\./g, "") || "0"}.${decimal}`;
  } else if (/^\d{1,3}(\.\d{3})+$/.test(corpo)) {
    normalizado = corpo.replace(/\./g, "");
  } else {
    normalizado = corpo;
  }
  if (!/^\d+(\.\d{1,2})?$/.test(normalizado)) return null;
  const n = Number(normalizado);
  if (!Number.isFinite(n)) return null;
  return negativo ? -n : n;
}

// "2026-05" -> "mai/2026". É o formato que o backend usa no as_of dos saldos.
// Número -> texto de campo editável, ao centavo e no formato que o parseMoney
// aceita. `String(x).replace(".", ",")` quebrava com o resto de uma subtração em
// float: 100.10 − 33.37 = 66.72999999999999, que o parseMoney recusa (mais de 2
// casas) e o formulário mandava 0. Inteiro continua sem casas ("550"), como antes.
// O Intl arredonda meio-centavo para longe do zero, como o backend (em_centavos).
const CAMPO = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 0, maximumFractionDigits: 2, useGrouping: false });
export function valorParaCampo(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "";
  return CAMPO.format(value + 0); // + 0 transforma -0 em 0
}

export function formatYm(ym: string): string {
  const [y, m] = ym.split("-").map(Number);
  if (!y || !m) return ym;
  const mes = new Date(y, m - 1, 1).toLocaleDateString("pt-BR", { month: "short" });
  return `${mes.replace(".", "")}/${y}`;
}

export function todayIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

// "2026-09-13" -> "13 set". Data curta pra linha de lista: no celular a lista
// é estreita e o ano quase nunca importa — todo lançamento visível é do mês
// que está selecionado no topo.
export function formatDiaMes(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  if (!y || !m || !d) return iso;
  const mes = new Date(y, m - 1, d).toLocaleDateString("pt-BR", { month: "short" });
  return `${d} ${mes.replace(".", "")}`;
}

/** Prévia das parcelas, para o formulário mostrar antes de salvar.
 *
 * Espelha `dividir_em_parcelas` de `app/cartao.py`, que é quem DECIDE: o valor
 * que vale é o que volta do servidor. Isto aqui existe só pra a tela poder
 * dizer "3 parcelas de R$ 300,00" enquanto a pessoa ainda está escolhendo.
 *
 * A conta é em centavos inteiros porque float não fecha — `100/3*3` não dá 100.
 * O que sobra vai na primeira parcela, que é a que aparece no mês da compra.
 */
export function dividirEmParcelas(total: number, parcelas: number): number[] {
  if (parcelas < 1) return [];
  const centavos = Math.round(total * 100);
  const base = Math.floor(centavos / parcelas);
  const resto = centavos - base * parcelas;
  return [(base + resto) / 100, ...Array(parcelas - 1).fill(base / 100)];
}

/** "2026-09" → "setembro/2026". Por extenso porque aparece em frase corrida
 *  ("1ª em setembro/2026"), onde "set/2026" lê como abreviação de formulário. */
export function formatMesPorExtenso(ano: number, mes: number): string {
  const nome = new Date(ano, mes - 1, 1).toLocaleDateString("pt-BR", { month: "long" });
  return `${nome}/${ano}`;
}

/** O sinal que vai na frente do valor, por tipo de categoria.
 *
 * Despesa e receita têm sinal fixo, e o valor guardado é sempre positivo.
 * Investimento não: aporte é positivo e retirada é negativa, no mesmo campo.
 * Por isso o menos dele vem do NÚMERO, não do tipo — sem isto, `Math.abs`
 * apagava o sinal e um aporte de 500 ficava idêntico à retirada de −500 que o
 * anulava.
 */
export function sinalDoValor(tipo: CategoryType | undefined, valor: number): string {
  if (tipo === "income") return "+";
  if (tipo === "expense") return "−";
  return valor < 0 ? "−" : "";
}
