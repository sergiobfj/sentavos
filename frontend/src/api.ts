// Conversa com o servidor. Toda chamada passa por `pedir`, que põe o token e
// transforma erro em mensagem que se lê.

import { apagarSessao, lerSessao } from "./sessao";

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
export const SESSAO_CAIU = "sentavos:sessao-caiu";

export class ErroDaApi extends Error {
  constructor(public status: number, mensagem: string) {
    super(mensagem);
  }
}

async function pedir<T>(caminho: string, opcoes: RequestInit = {}, login = false): Promise<T> {
  const token = lerSessao()?.token;
  let r: Response;
  try {
    r = await fetch(`${BASE}${caminho}`, {
      ...opcoes,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    });
  } catch {
    throw new ErroDaApi(0, "Sem conexão com o servidor. Confira a internet e tente de novo.");
  }
  if (r.status === 401 && !login) {
    apagarSessao();
    window.dispatchEvent(new Event(SESSAO_CAIU));
    throw new ErroDaApi(401, "Sua sessão terminou. Entre de novo.");
  }
  if (!r.ok) {
    let msg = "Algo deu errado. Tente de novo.";
    try {
      const corpo = await r.json();
      if (typeof corpo?.detail === "string") msg = corpo.detail;
      else if (Array.isArray(corpo?.detail)) msg = "Confira os valores digitados.";
    } catch {
      /* resposta sem JSON */
    }
    if (r.status === 429) msg = "Muitas tentativas. Espere alguns minutos.";
    throw new ErroDaApi(r.status, msg);
  }
  return r.status === 204 ? (undefined as T) : r.json();
}

const enviar = (metodo: string, corpo?: unknown): RequestInit => ({
  method: metodo,
  body: corpo === undefined ? undefined : JSON.stringify(corpo),
});

/** Instante de agora, pra lançamento de hoje: sem ele, o saldo não sabe se veio antes ou depois. */
const agora = () => new Date().toISOString();

// ---------- Tipos ----------

export interface ItemDoMes {
  chave: string;
  tipo: "fatura" | "conta_fixa";
  descricao: string;
  valor: number;
  vence: string;
  atrasada: boolean;
  icone: string | null;
  invoice_id: number | null;
  commitment_id: number | null;
  commitment_no: number | null;
}

export interface ContaComSaldo {
  id: number;
  nome: string;
  saldo: number | null;
  informado_em: string | null;
}

export interface Inicio {
  ano: number;
  mes: number;
  hoje: string;
  precisa_comecar: boolean;
  somente_leitura: boolean;
  saldo: number | null;
  contas: ContaComSaldo[];
  a_pagar: ItemDoMes[];
  a_receber: ItemDoMes[];
  total_a_pagar: number;
  total_a_receber: number;
  sobra: number | null;
  gasto_no_mes: number;
  recebido_no_mes: number;
}

export interface Categoria {
  id: number;
  name: string;
  type: "expense" | "income" | "investment";
  icon: string;
  color: string;
  archived: boolean;
}

export interface Cartao {
  id: number;
  name: string;
  closing_day: number;
  due_day: number;
  archived: boolean;
}

export interface Lancamento {
  id: number;
  date: string;
  description: string;
  amount_paid: number | null;
  amount_planned: number | null;
  category_id: number;
  payment_method: "cash" | "credit" | null;
  account_id: number | null;
  account_name: string | null;
  card_name: string | null;
  purchase_id: number | null;
  installment_no: number | null;
  installments: number | null;
  purchase_total: number | null;
  commitment_id: number | null;
}

export interface Fatura {
  id: number;
  card_id: number;
  card_name: string;
  year: number;
  month: number;
  closing_date: string;
  due_date: string;
  total: number;
  paid: number;
  remaining: number;
  status: string;
  item_count: number;
}

export interface FaturasDoMes {
  cards: { card_id: number; name: string; current: Fatura | null; next: Fatura | null }[];
}

export interface ItemDaFatura {
  transaction_id: number;
  date: string;
  description: string;
  amount: number;
  category_name: string;
  icon: string;
  installment_no: number | null;
  installments: number | null;
  purchase_id: number;
}

export interface FaturaDetalhe extends Fatura {
  items: ItemDaFatura[];
}

export interface ContaFixa {
  id: number;
  description: string;
  amount: number;
  category_id: number;
  first_due: string;
  installments: number | null;
  direction: "saida" | "entrada";
  icon: string;
  status: "ativo" | "quitado" | "encerrado" | "cancelado";
  next: { number: number; due_date: string; amount: number } | null;
}

export interface Movimento {
  date: string;
  amount: number;
  description: string;
  source: string;
}

export interface Comeco {
  contas: { nome: string; saldo: number }[];
  cartoes: { nome: string; fecha: number; vence: number }[];
  fixas: { descricao: string; valor: number; dia: number; tipo: "pagar" | "receber" }[];
}

// ---------- Chamadas ----------

export const api = {
  entrar: (email: string, senha: string) =>
    pedir<{ access_token: string }>("/auth/login", enviar("POST", { email, senha }), true),

  inicio: (ano?: number, mes?: number) =>
    pedir<Inicio>(ano ? `/simples/inicio?year=${ano}&month=${mes}` : "/simples/inicio"),
  comecar: (dados: Comeco) => pedir("/simples/comecar", enviar("POST", dados)),
  categoriasPadrao: () => pedir("/simples/categorias-padrao", enviar("POST")),

  categorias: () => pedir<Categoria[]>("/categories"),
  criarCategoria: (nome: string, tipo: "expense" | "income", icone: string) =>
    pedir<Categoria>("/categories", enviar("POST", { name: nome, type: tipo, icon: icone, color: "#868e96" })),

  cartoes: () => pedir<Cartao[]>("/cards"),
  criarCartao: (nome: string, fecha: number, vence: number) =>
    pedir<Cartao>("/cards", enviar("POST", { name: nome, closing_day: fecha, due_day: vence, finalidade: "pessoal" })),
  arquivarCartao: (id: number) => pedir(`/cards/${id}`, enviar("PATCH", { archived: true })),

  criarConta: (nome: string) =>
    pedir<{ id: number }>("/accounts", enviar("POST", { name: nome, type: "checking" })),
  informarSaldo: (conta: number, saldo: number) =>
    pedir(`/accounts/${conta}/snapshots`, enviar("POST", { balance: saldo, observed_at: agora() })),
  movimentos: (conta: number) => pedir<Movimento[]>(`/accounts/${conta}/movimentos`),

  lancamentos: (ano: number, mes: number) => pedir<Lancamento[]>(`/transactions?year=${ano}&month=${mes}`),
  gastarOuReceber: (d: { data: string; descricao: string; valor: number; categoria: number; conta: number }) =>
    pedir("/transactions", enviar("POST", {
      date: d.data, description: d.descricao, amount_paid: d.valor, category_id: d.categoria,
      payment_method: "cash", account_id: d.conta, occurred_at: d.data === hojeLocal() ? agora() : null,
    })),
  comprarNoCartao: (d: { data: string; descricao: string; valor: number; categoria: number; cartao: number; parcelas: number }) =>
    pedir("/purchases", enviar("POST", {
      card_id: d.cartao, category_id: d.categoria, description: d.descricao, total_amount: d.valor,
      installments: d.parcelas, purchase_date: d.data,
    })),
  apagarLancamento: (id: number) => pedir(`/transactions/${id}`, enviar("DELETE")),
  apagarCompra: (id: number) => pedir(`/purchases/${id}`, enviar("DELETE")),

  faturas: (ano: number, mes: number) => pedir<FaturasDoMes>(`/invoices/summary?year=${ano}&month=${mes}`),
  fatura: (id: number) => pedir<FaturaDetalhe>(`/invoices/${id}`),
  pagarFatura: (id: number, valor: number, conta: number) =>
    pedir(`/invoices/${id}/payments`, enviar("POST", {
      date: hojeLocal(), amount: valor, account_id: conta, occurred_at: agora(), pedido: crypto.randomUUID(),
    })),

  contasFixas: () => pedir<ContaFixa[]>("/commitments"),
  criarContaFixa: (d: { descricao: string; valor: number; categoria: number; primeiro: string }) =>
    pedir("/commitments", enviar("POST", {
      description: d.descricao, amount: d.valor, category_id: d.categoria, first_due: d.primeiro,
      installments: null, interval_months: 1, confirmed: true,
    })),
  pagarContaFixa: (id: number, numero: number, valor: number, conta: number) =>
    pedir(`/commitments/${id}/ocorrencias/${numero}/pagar`, enviar("POST", {
      amount: valor, account_id: conta, date: hojeLocal(), occurred_at: agora(),
    })),
  removerContaFixa: async (id: number) => {
    try {
      await pedir(`/commitments/${id}`, enviar("DELETE"));
    } catch (e) {
      // Já tem pagamento registrado: encerra a partir de hoje, sem apagar o histórico.
      if (e instanceof ErroDaApi && e.status === 409) {
        await pedir(`/commitments/${id}`, enviar("PATCH", { cancelled_on: hojeLocal() }));
      } else throw e;
    }
  },
};

function hojeLocal(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
