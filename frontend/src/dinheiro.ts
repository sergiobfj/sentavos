// Dinheiro e datas na tela. O cálculo é do servidor; aqui só se mostra e se lê.

const real = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });

/** R$ 1.234,56. Nulo vira "—" (não sei), nunca R$ 0,00. */
export function reais(valor: number | null | undefined): string {
  if (valor === null || valor === undefined) return "—";
  // −0,00 não existe pra quem lê.
  const v = Math.abs(valor) < 0.005 ? 0 : valor;
  return real.format(v);
}

/**
 * Lê o que a pessoa digitou ("1.234,56", "1234,5", "12.50", "R$ 30") e devolve
 * em centavos inteiros, ou null se não for um valor. Inteiro evita 0,1 + 0,2.
 */
export function lerCentavos(texto: string): number | null {
  let t = texto.replace(/[R$\s]/g, "");
  if (!t) return null;
  const virgula = t.lastIndexOf(",");
  const ponto = t.lastIndexOf(".");
  if (virgula >= 0 && virgula > ponto) {
    t = t.replace(/\./g, "").replace(",", ".");
  } else if (ponto >= 0 && virgula < 0) {
    // "1.234" é milhar; "12.50" é decimal (duas casas ou menos depois do ponto).
    const casas = t.length - ponto - 1;
    if (casas === 3 && t.indexOf(".") === ponto) t = t.replace(".", "");
  } else {
    t = t.replace(/,/g, "");
  }
  if (!/^-?\d+(\.\d{0,2})?$/.test(t)) return null;
  const [inteiro, frac = ""] = t.split(".");
  const sinal = inteiro.startsWith("-") ? -1 : 1;
  return sinal * (Math.abs(parseInt(inteiro, 10)) * 100 + parseInt((frac + "00").slice(0, 2), 10));
}

/** Centavos inteiros -> número com duas casas, como a API recebe. */
export const deCentavos = (c: number) => Math.round(c) / 100;

/** Valor (número da API) -> texto pra campo de edição ("1234,50"). */
export function paraCampo(valor: number): string {
  return valor.toFixed(2).replace(".", ",");
}

const MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
  "setembro", "outubro", "novembro", "dezembro"];

export const nomeDoMes = (mes: number) => MESES[mes - 1];

/** "2026-12-05" -> Date local, sem o deslocamento de fuso do `new Date(iso)`. */
export function dataLocal(iso: string): Date {
  const [a, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(a, m - 1, d);
}

/** Hoje no formato da API ("2026-12-04"), no fuso de quem usa. */
export function hojeIso(desloca = 0): string {
  const d = new Date();
  d.setDate(d.getDate() + desloca);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** "05/12" */
export function diaMes(iso: string): string {
  const [, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}`;
}

/** "hoje", "amanhã", "ontem", "sexta, 05/12" */
export function quando(iso: string): string {
  const alvo = dataLocal(iso);
  const hoje = dataLocal(hojeIso());
  const dias = Math.round((alvo.getTime() - hoje.getTime()) / 86400000);
  if (dias === 0) return "hoje";
  if (dias === 1) return "amanhã";
  if (dias === -1) return "ontem";
  const semana = alvo.toLocaleDateString("pt-BR", { weekday: "long" }).split("-")[0];
  return `${semana}, ${diaMes(iso)}`;
}
