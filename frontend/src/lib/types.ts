// Espelha os modelos do backend (app/models.py)

export type CategoryType = "expense" | "income" | "investment";
export type ExpenseClass = "fixed" | "variable";

export interface Category {
  id: number;
  name: string;
  type: CategoryType;
  color: string;
  icon: string;
  // Arquivada some do formulário de lançamento mas continua no banco: os
  // lançamentos antigos apontam pra ela.
  archived: boolean;
  // Só despesa. Nula = consumo; o lançamento pode sobrescrever.
  default_nature?: Natureza | null;
}

// Natureza do gasto (ver lib/natureza.ts). Só em despesa.
export type Natureza = "consumption" | "asset_acquisition" | "financial";

// Com `incluir_uso=1`: quanto a categoria já foi usada. É o que trava a troca
// de tipo — a API recusa, e a tela nem oferece.
export interface CategoryComUso extends Category {
  transactions: number;
  purchases: number;
  budgets: number;
}

export type CategoryCreate = Omit<Category, "id" | "archived">;
export type CategoryUpdate = Partial<CategoryCreate> & { archived?: boolean };

// Como o dinheiro sai (ou não sai) da conta.
//
// `null` é um terceiro estado e é de propósito: os lançamentos anteriores ao
// cartão não têm essa informação, e inventá-la seria pior que admitir que ela
// falta. A Carteira conta esses como saída — é como já eram contados — e a tela
// avisa quantos ainda estão sem resposta.
export type PaymentMethod = "cash" | "credit";

export const PAYMENT_METHOD_LABEL: Record<PaymentMethod, string> = {
  cash: "À vista",
  credit: "Cartão",
};

// Quem consumiu o gasto. Só existe em despesa — receita e investimento ficam
// nulos, porque reembolso da empresa ainda não tem regra decidida.
//
// `null` num lançamento antigo é "não definida": o filtro Todos inclui, os
// outros não, e a tela avisa quanto ficou de fora.
export type Finalidade = "pessoal" | "familia" | "empresa";
export type FiltroFinalidade = Finalidade | "todos";

export const FINALIDADES: Finalidade[] = ["pessoal", "familia", "empresa"];

export const FINALIDADE_LABEL: Record<Finalidade, string> = {
  pessoal: "Pessoal",
  familia: "Família",
  empresa: "Empresa",
};

export interface Transaction {
  due_unknown?: boolean;
  expense_class?: ExpenseClass | null;
  effective_expense_class?: ExpenseClass | null;
  id: number;
  date: string; // ISO date (YYYY-MM-DD) — a competência: o mês em que isto conta
  description: string;
  amount_planned: number | null;
  amount_paid: number | null;
  note: string | null;
  category_id: number;
  payment_method: PaymentMethod | null;
  finalidade?: Finalidade | null;

  // ---------- Só em parcela de compra no cartão ----------
  // Vêm calculados do backend pra a linha da lista poder dizer
  // "Notebook · Compras · Nubank 2/3" sem uma chamada por linha.
  purchase_id?: number | null;
  installment_no?: number | null;
  invoice_id?: number | null;
  installments?: number | null;
  purchase_total?: number | null;
  purchase_date?: string | null;
  card_id?: number | null;
  card_name?: string | null;
  card_finalidade?: Finalidade | null;

  // ---------- Só na baixa de um compromisso ----------
  // "Financiamento 3/48": o lançamento que pagou aquela ocorrência. Apagá-lo
  // devolve a ocorrência para "a pagar".
  commitment_id?: number | null;
  commitment_no?: number | null;
  commitment_description?: string | null;
  commitment_installments?: number | null;

  // ---------- Conta ----------
  // De onde saiu / onde entrou. Nula = "conta não informada" (o histórico, a
  // compra no cartão, o previsto). O nome vem pronto pra lista.
  account_id?: number | null;
  account_name?: string | null;
  // Instante, quando se sabe (lançamento de hoje): separa "antes" e "depois"
  // de um saldo observado no mesmo dia.
  occurred_at?: string | null;

  // ---------- Natureza ----------
  // A escolhida neste lançamento (nula = herda da categoria) e a que vale,
  // pronta do servidor. Nulas fora da despesa.
  nature?: Natureza | null;
  effective_nature?: Natureza | null;
}

export type TransactionCreate = Omit<
  Transaction,
  | "id" | "purchase_id" | "installment_no" | "invoice_id" | "installments"
  | "purchase_total" | "purchase_date" | "card_id" | "card_name" | "card_finalidade"
  | "commitment_id" | "commitment_no" | "commitment_description" | "commitment_installments"
  | "account_name" | "effective_nature"
>;
export type TransactionUpdate = Partial<TransactionCreate>;

/** Parcela não é lançamento solto: as N somam o valor da compra. Editar ou
 *  apagar uma sozinha quebraria esse total, então a API recusa (409) e a tela
 *  manda pra compra. */
export function ehParcela(t: Transaction): boolean {
  return t.purchase_id != null;
}

// A meta de gasto de uma categoria num mês. "Orçado" (meta do mês) é outra
// coisa que "previsto" (amount_planned dos lançamentos) — as duas convivem.
export interface Budget {
  id: number;
  category_id: number;
  year: number;
  month: number;
  amount: number;
}

export type BudgetSet = Omit<Budget, "id">;

export interface BudgetSummaryItem {
  category_id: number;
  category_name: string;
  category_type: CategoryType;
  color: string;
  icon: string;
  archived: boolean;
  budget_id: number | null;
  // O teto do mês. Zero (ou budget_id nulo) é categoria sem teto — gastar nela
  // continua valendo, só não há régua pra comparar.
  //
  // Existiu aqui a caixinha acumulativa (has_envelope, carried_in, available):
  // o que sobrava num mês virava saldo do seguinte. Saiu porque o número
  // dependia de todo o passado — uma meta esquecida em janeiro voltava como
  // dívida em setembro. Cada mês agora se explica sozinho.
  budgeted: number;
  planned: number;
  paid: number;
}

export interface BudgetSummaryTotals {
  budgeted: number;
  planned: number;
  paid: number;
}

/** Os dois eixos do mês, que eram o mesmo número até o cartão existir.
 *
 *  Gastei 1.200 (500 à vista + 700 no cartão) e saiu da conta 500 — o cartão sai
 *  quando a fatura for paga. Vem junto do resumo de orçamento porque a tela de
 *  Início já pede esse resumo: uma chamada a mais ali seria espera por nada. */
export interface Caixa {
  // Dinheiro de verdade
  entrou: number;
  saiu_a_vista: number;
  investido: number;
  faturas_pagas: number;
  carteira: number;
  // O que foi consumido — é o número das metas
  gasto_total: number;
  no_cartao: number;
  // O gasto total pelas três naturezas (somam gasto_total).
  custo_de_vida: number;
  aquisicoes: number;
  financeiro: number;
  // Transição: despesa anterior ao cartão, ainda sem forma de pagamento
  sem_forma_definida: number;
  sem_forma_definida_qtd: number;
  // Compromisso
  faturas_do_mes: number;
  faturas_em_aberto: number;
  // Continua vindo da API, mas saiu da tela: subtraía faturas de meses futuros
  // do fluxo de UM mês, misturando dois horizontes num número só.
  apos_faturas: number;
}

export interface BudgetSummary {
  year: number;
  month: number;
  items: BudgetSummaryItem[];
  // Continua medindo GASTO: compra no cartão consome a meta no mês da parcela,
  // mesmo sem ter saído da conta.
  totals: Record<CategoryType, BudgetSummaryTotals>;
  caixa: Caixa;
}

// ---------- Cartão de crédito ----------

export interface Card {
  id: number;
  name: string;
  closing_day: number;
  due_day: number;
  archived: boolean;
  // Nulo só nos cartões anteriores à finalidade — a tela pede a classificação.
  finalidade: Finalidade | null;
}

export type CardCreate = Omit<Card, "id" | "archived" | "finalidade"> & { finalidade: Finalidade };
export type CardUpdate = Partial<CardCreate> & { archived?: boolean };

export type InvoiceStatus = "aberta" | "parcial" | "paga" | "atrasada" | "a_preencher";

export const INVOICE_STATUS_LABEL: Record<InvoiceStatus, string> = {
  aberta: "Aberta",
  parcial: "Parcial",
  paga: "Paga",
  atrasada: "Atrasada",
  a_preencher: "A preencher",
};

export interface Invoice {
  due_unknown?: boolean;
  id: number;
  card_id: number;
  card_name: string;
  // Referência = mês do VENCIMENTO, que é como o banco chama a fatura.
  year: number;
  month: number;
  closing_date: string;
  due_date: string;
  total: number | null;
  paid: number;
  remaining: number | null;
  status: InvoiceStatus;
  item_count: number;
  manual?: boolean;
}

export interface InvoiceItem {
  planned?: boolean;
  transaction_id: number;
  date: string;
  description: string;
  amount: number;
  category_id: number;
  category_name: string;
  color: string;
  icon: string;
  // Nulos em compra de uma parcela só: "1/1" não informa nada.
  installment_no: number | null;
  installments: number | null;
  purchase_id: number;
  purchase_total: number;
  purchase_date: string;
  finalidade: Finalidade | null;
}

export interface InvoicePayment {
  id: number;
  invoice_id: number;
  date: string;
  amount: number;
  note: string | null;
  account_id?: number | null;
  card_id: number;
  card_name: string;
  invoice_year: number;
  invoice_month: number;
}

export interface InvoiceDetail extends Invoice {
  statement_items?: {id:number; description:string; amount:number; finalidade:Finalidade}[];
  // Lançamentos cobrados na fatura sem a compra que os explicaria. A API não
  // os cria; quando existem (script, banco editado), entram no total e aparecem
  // aqui para a composição não ficar menor que o total sem aviso.
  unlinked_items?: {transaction_id:number; date:string; description:string; amount:number; planned:boolean; category_name:string; reason:string}[];
  unlinked_total?: number;
  responsibility_totals?: Record<string,number>;
  items_total?: number;
  discrepancy?: number | null;
  items: InvoiceItem[];
  payments: InvoicePayment[];
}

export interface CardInvoices {
  card_id: number;
  name: string;
  closing_day: number;
  due_day: number;
  archived: boolean;
  current: Invoice | null;
  next: Invoice | null;
  open_total: number;
}

export interface InvoicesSummary {
  unknown_this_month?: number;
  year: number;
  month: number;
  cards: CardInvoices[];
  payments: InvoicePayment[];
  due_this_month: number;
  paid_this_month: number;
  open_total: number;
}

export interface Purchase {
  planned?: boolean;
  expense_class?: ExpenseClass | null;
  id: number;
  card_id: number;
  card_name: string;
  category_id: number;
  category_name: string;
  color: string;
  icon: string;
  description: string;
  total_amount: number;
  installments: number;
  purchase_date: string;
  note: string | null;
  finalidade: Finalidade | null;
  installment_amounts: number[];
  paid_installments: number;
  // Com fatura paga, valor/parcelas/cartão/data não mudam mais: mexer
  // reescreveria uma fatura que já foi cobrada.
  locked: boolean;
}

export interface PurchaseCreate {
  planned?: boolean;
  expense_class?: ExpenseClass | null;
  card_id: number;
  category_id: number;
  description: string;
  total_amount: number;
  installments: number;
  purchase_date: string;
  note?: string | null;
  // Sem ela, a do cartão.
  finalidade?: Finalidade | null;
}

export type PurchaseUpdate = Partial<PurchaseCreate>;

// ---------- Relatórios ----------
// Agregados no servidor: a tela desenha, não soma. Reagrupar lançamento cru
// aqui duplicaria a regra de gasto × caixa.

export interface MonthlyPoint {
  year: number;
  month: number;
  // Gasto por competência, estreitado pela finalidade.
  expense: number;
  expense_total: number;
  expense_sem_finalidade: number;
  // O mesmo gasto (com o filtro) pelas naturezas; somam `expense`.
  consumption: number;
  asset_acquisition: number;
  financial: number;
  // Caixa — sempre da conta inteira.
  income: number;
  investment: number;
  invoice_payments: number;
  cash_flow: number;
}

export interface MonthlyReport {
  finalidade: FiltroFinalidade;
  months: MonthlyPoint[];
}

export interface CategorySlice {
  category_id: number;
  name: string;
  icon: string;
  color: string;
  archived: boolean;
  value: number;
  // Sobre o total do filtro, sem arredondar.
  pct: number;
}

export interface CategoryReport {
  year: number;
  month: number;
  finalidade: Finalidade | null;
  natureza: Natureza | null;
  total: number;
  categories: CategorySlice[];
  others: { value: number; pct: number; count: number } | null;
  sem_finalidade: { count: number; value: number };
}

export interface CandidatoAPagamento {
  id: number;
  date: string;
  description: string;
  amount: number;
  category_name: string;
  payment_method: PaymentMethod | null;
}

export const CATEGORY_TYPE_LABEL: Record<CategoryType, string> = {
  expense: "Despesa",
  income: "Receita",
  investment: "Investimento",
};

// ---------- Patrimônio ----------
// Transaction é fluxo; aqui é estoque — quanto cada coisa vale num mês.

export type AssetClass =
  | "checking"
  | "fixed_income"
  | "equity"
  | "crypto"
  | "real_estate"
  | "vehicle"
  | "debt";

export interface Asset {
  id: number;
  name: string;
  asset_class: AssetClass;
  note: string | null;
  // Quanto do CDI a aplicação paga (115 = 115% do CDI). Nulo = não rende, que
  // é o caso de conta corrente, imóvel e carro.
  cdi_percent: number | null;
  // Entra no "quanto tenho agora" do planejamento? Nulo = o padrão (só Conta).
  include_in_planning?: boolean | null;
}

export type AssetCreate = Omit<Asset, "id" | "cdi_percent" | "include_in_planning"> & {
  cdi_percent?: number | null;
  include_in_planning?: boolean | null;
};
export type AssetUpdate = Partial<AssetCreate>;

export interface AssetSnapshotSet {
  asset_id: number;
  year: number;
  month: number;
  value: number;
  // O dia em que o saldo foi lido. Sem ele, o servidor usa hoje quando o mês
  // é o corrente.
  observed_on?: string | null;
  // Saldo lançado por conferência (o motivo). Só muda quando vem no pedido.
  reconciliation_note?: string | null;
}

export interface AssetSummaryItem {
  asset_id: number;
  name: string;
  asset_class: AssetClass;
  liability: boolean;
  note: string | null;
  cdi_percent: number | null;
  // Quanto a aplicação DEVERIA render no mês, pela taxa declarada. Bruto: não
  // desconta imposto de renda nem IOF. Null quando não há taxa, ou quando o
  // CDI ainda não foi informado nas configurações.
  expected_yield: number | null;
  // Null quando o valor foi herdado de um mês anterior: não há saldo deste
  // mês pra editar, então a tela mostra de quando ele é (as_of).
  snapshot_id: number | null;
  value: number;
  previous: number;
  change: number;
  // Só quando o saldo DESTE mês foi lançado por conferência: houve movimento
  // de valor desconhecido, então o rendimento do mês não é apurável.
  reconciliation_note?: string | null;
  // Do mês corrente em diante, saldo herdado de mês anterior é só o último
  // conhecido: `value` diz qual era, mas ele não soma em total nenhum.
  stale?: boolean;
  as_of: string | null;
}

export interface AssetClassTotal {
  value: number;
  previous: number;
}

export interface AssetSummary {
  year: number;
  month: number;
  items: AssetSummaryItem[];
  by_class: Record<AssetClass, AssetClassTotal>;
  assets: number;
  liabilities: number;
  net_worth: number;
  previous_net_worth: number;
  // O que ficou fora dos totais por estar desatualizado.
  stale_count?: number;
  stale_assets?: number;
  stale_liabilities?: number;
  // Contas financeiras: entram no patrimônio líquido, não em `assets`.
  accounts?: {
    account_id: number;
    name: string;
    type: string;
    restricted: boolean;
    archived: boolean;
    balance: number | null;
    quality: "reconciliado" | "calculado" | "desatualizado" | "sem_saldo";
    observed_at: string | null;
  }[];
  accounts_total?: number;
  previous_accounts_total?: number;
  // Variação do mês sem cadastro (new_total); nula com ativo desatualizado.
  variation?: number | null;
  new_total?: number;
}

export const ASSET_CLASS_LABEL: Record<AssetClass, string> = {
  checking: "Conta",
  fixed_income: "Renda fixa",
  equity: "Renda variável",
  crypto: "Cripto",
  real_estate: "Imóvel",
  vehicle: "Veículo",
  debt: "Dívida",
};

// A ordem em que as classes aparecem na tela: líquido primeiro, dívida no fim.
export const ASSET_CLASS_ORDER: AssetClass[] = [
  "checking",
  "fixed_income",
  "equity",
  "crypto",
  "real_estate",
  "vehicle",
  "debt",
];

// Espelha INVESTMENT_CLASSES do backend — a aba de Investimento filtra por elas.
export const INVESTMENT_CLASSES: AssetClass[] = ["fixed_income", "equity", "crypto"];
