import CompromissoForm from "../components/planejamento/CompromissoForm";
import { useAuth } from "../lib/auth";
import { useState } from "react";
import { Link } from "react-router-dom";
import { LoadError, SectionTitle, Summary } from "../components/essencial/Common";
import { EntryEditor } from "../components/essencial/Common";
import type { Transaction } from "../lib/types";
import BillActions from "../components/essencial/BillActions";

import { useCommitment, useCommitments, useInvoicesSummary, useInvoiceDetails, useMonthSummary, useCategories, useReconciliation, useTransactions } from "../lib/queries";
import { usePeriod } from "../lib/period";
import { formatDiaMes, formatMoney } from "../lib/format";
import type { PlanoItem, ReconciliationItem } from "../lib/tiposPlanejamento";

function BillRow({ name, value, detail, status, onClick, to }: { name: string; value: number | null; detail: string; status: string; onClick?: () => void; to?: string }) {
  const content = <><span><strong>{name}</strong><small>{detail}</small></span><span className="e-bill-amount"><b className="tnum">{value==null?"A confirmar":formatMoney(value)}</b><small data-tone={status==="Paga"?"positive":status==="Abatida"?undefined:"attention"}>{status}{(onClick||to)&&<span className="e-row-chevron" aria-hidden="true">›</span>}</small></span></>;
  return to ? <Link to={to} className="e-bill-row">{content}</Link> : onClick ? <button type="button" className="e-bill-row e-bill-button" onClick={onClick}>{content}</button> : <div className="e-bill-row">{content}</div>;
}

export default function ContasAPagar() {
  const { period } = usePeriod();
  const { sessao } = useAuth();
  const [creating,setCreating] = useState(false);
  const [selected, setSelected] = useState<{ due?: PlanoItem; review?: ReconciliationItem } | null>(null);
  const summary = useMonthSummary();
  const categories = useCategories(true);
  const [editing,setEditing] = useState<Transaction|null>(null);
  const transactions = useTransactions();
  const invoices = useInvoicesSummary();
  const reconciliation = useReconciliation(period);
  const invoiceDetails = useInvoiceDetails((invoices.data?.payments??[]).map(p=>p.invoice_id));

  const commitments = useCommitments();
  const hunter = commitments.data?.find(c => /Hunter 350/i.test(c.description));
  const hunterDetail = useCommitment(hunter?.id ?? null);
  const month = summary.data?.month;
  const r = summary.data;
  const linkedBills = new Set((reconciliation.data?.items??[])
    .filter(i=>i.kind==="obrigacao" && !i.link_missing && i.transaction_id!=null)
    .map(i=>i.transaction_id));
  // Recorte de apresentação: compras cotidianas continuam em Lançamentos.
  // A classificação e os vínculos existentes identificam a obrigação, nunca o nome/valor.
  const view = {due:r?.due??[], estimated:r?.estimated??[],review:r?.review??[],toPay:r?.to_pay,toCheck:r?.to_check,
    paidCash:(transactions.data??[]).filter(t=>r?.paid_cash_ids.includes(t.id) &&
      (t.effective_expense_class==="fixed" || t.commitment_id!=null || linkedBills.has(t.id)))};
  const abated = (hunterDetail.data?.schedule ?? []).filter(o=>o.status==="abatida" && o.due_date.slice(0,7)===`${period.year}-${String(period.month).padStart(2,"0")}`);
  const settledInvoices = new Set(invoiceDetails.filter(q=>q.data?.status==="paga").map(q=>q.data!.id));
  const invoicePayments = (invoices.data?.payments??[]).filter(p=>settledInvoices.has(p.invoice_id));
  const paidLoading = transactions.isPending || invoices.isPending || reconciliation.isPending || invoiceDetails.some(q=>q.isPending);
  const paidError = reconciliation.error || invoiceDetails.find(q=>q.error)?.error;
  const paid = invoicePayments.reduce((n,p)=>n+p.amount,0)+view.paidCash.reduce((n,t)=>n+(t.amount_paid??0),0);
  const checkCount = view.review.length + view.estimated.length;
  return <div className="e-page e-bills">
    <SectionTitle title="Contas"><Link to="/carteira/cartoes">Faturas ›</Link></SectionTitle>{!sessao?.somenteLeitura&&<button className="btn btn-ghost" onClick={()=>setCreating(true)}>Nova conta a pagar</button>}{creating&&<CompromissoForm titulo="Nova conta a pagar" inicial={{installments:1}} onClose={()=>setCreating(false)}/>}
    <LoadError error={summary.error || transactions.error || invoices.error || commitments.error || hunterDetail.error || paidError} />
    <Summary items={[{label:"A pagar",value:summary.data?.empty||summary.data?.invoices_unknown&&!view.toPay?null:month?view.toPay:null,text:summary.data?.invoices_unknown?"A preencher":"Nenhum lançamento"},{label:"A conferir",value:null,text:month?`${checkCount} ${checkCount===1?"item":"itens"}`:"—",tone:checkCount?"attention":undefined,note:month&&(view.toCheck??0)>0?`${formatMoney(view.toCheck)} neste mês`:undefined},{label:"Já pagas",value:month&&!paidLoading&&!paidError?paid:null}]} />
    <section className="e-bill-section" aria-label="A pagar">
    <SectionTitle title="A pagar"><span className="e-section-count">{view.due.length}</span></SectionTitle>
    <div className="e-list">{view.due.map(i=><BillRow key={i.key} name={`${i.description}${i.label?` · ${i.label}`:""}`} value={i.remaining} detail={`${i.source==="cartao"?"Fatura · ":""}${i.due_unknown?"Vencimento não informado":`vence ${formatDiaMes(i.date)}`}${i.source==="cartao"&&i.amount>i.remaining?` · pago ${formatMoney(i.amount-i.remaining)}`:""}`} status={i.status==="vencido"?"Vencida":"A pagar"} to={i.invoice_id!=null?"/carteira/cartoes":undefined} onClick={()=>{const t=transactions.data?.find(t=>t.id===i.transaction_id);if(t)setEditing(t);else setSelected({due:i});}}/>)}{!view.due.length&&<p className="e-empty">Nenhuma obrigação confirmada pendente neste mês.</p>}</div>
    </section>
    <section className="e-bill-section e-bill-review" aria-label="A conferir">
    <SectionTitle title="A conferir"><span className="e-section-count">{checkCount}</span></SectionTitle>
    <div className="e-list">{view.review.map(i=>{const installments=Number(i.prefill?.installments??1);const parcel=Number(i.prefill?.amount??(i.amount&&installments>1?i.amount/installments:0));const quote=i.prefill?.bill_visibility==="quote"||i.prefill?.confirmed===false;return <BillRow key={`review-${i.id}`} name={i.description} value={i.amount} detail={installments>1?`${installments} × ${formatMoney(parcel)} · datas a confirmar`:quote?"Cotação · contratação a confirmar":i.date?`Referência ${formatDiaMes(i.date)}`:"Vencimento não informado"} status={quote?"Cotação":installments>1?"Datas a confirmar":"A conferir"} onClick={()=>setSelected({review:i})}/>;})}{view.estimated.map(i=><BillRow key={i.key} name={i.description} value={i.remaining} detail={`Previsto para ${formatDiaMes(i.date)}`} status="Previsto" onClick={()=>setSelected({due:i})}/>)}{!view.review.length&&!view.estimated.length&&<p className="e-empty">Nada para conferir neste mês.</p>}</div>
    {checkCount>0&&<p className="e-bills-count-note">Valores a confirmar, cotações e parcelas sem data ficam fora de A pagar.</p>}
    </section>
    <section className="e-bill-section e-bill-paid" aria-label="Já pagas">
    <SectionTitle title="Já pagas" />
    <div className="e-list">{invoicePayments.map(p=><BillRow key={`invoice-payment-${p.id}`} name={`Fatura ${p.card_name}`} value={p.amount} detail={`Pago em ${formatDiaMes(p.date)} · fatura ${String(p.invoice_month).padStart(2,"0")}/${p.invoice_year}`} status="Paga" to="/carteira/cartoes"/>)}{view.paidCash.map(t=><BillRow key={`paid-${t.id}`} name={t.description} value={t.amount_paid??0} detail={`Pago em ${formatDiaMes(t.date)}${t.account_name?` · ${t.account_name}`:""}`} status="Paga" to="/lancamentos"/>)}{paidLoading?<p className="e-empty">Carregando contas quitadas…</p>:!paidError&&!invoicePayments.length&&!view.paidCash.length&&<p className="e-empty">Nenhuma obrigação ou fatura quitada neste mês.</p>}</div>
    </section>
    {!!abated.length&&<section className="e-bill-section" aria-label="Abatidas"><SectionTitle title="Abatidas"/><div className="e-list">{abated.map(o=><BillRow key={`abatida-${o.number}`} name={`${hunter!.description} · ${o.label}`} value={o.amount} detail={`Venceria ${formatDiaMes(o.due_date)} · sem saída de caixa`} status="Abatida" />)}</div></section>}
    <p className="e-bills-footnote">Faturas contam uma vez, no vencimento. Abatimentos não saem da conta.</p>
    {editing&&<EntryEditor transaction={editing} categories={categories.data??[]} onClose={()=>setEditing(null)}/>}
    {selected&&<BillActions due={selected.due} review={selected.review} onClose={()=>setSelected(null)}/>}
  </div>;
}
