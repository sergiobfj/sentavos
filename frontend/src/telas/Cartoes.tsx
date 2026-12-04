// Cartões: a fatura deste mês de cada cartão (quanto, quando vence, pagar) e a próxima.

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, type ContaComSaldo, type Fatura } from "../api";
import { diaMes, nomeDoMes, quando, reais } from "../dinheiro";
import { Carregando, Erro, Folha } from "../partes/comum";
import { Pagar } from "../partes/Pagar";

export function Cartoes({ hoje, contas, somenteLeitura }:
  { hoje: { ano: number; mes: number }; contas: ContaComSaldo[]; somenteLeitura: boolean }) {
  const faturas = useQuery({ queryKey: ["faturas", hoje.ano, hoje.mes], queryFn: () => api.faturas(hoje.ano, hoje.mes) });
  const [pagar, setPagar] = useState<Fatura | null>(null);
  const [ver, setVer] = useState<Fatura | null>(null);

  if (faturas.isLoading) return <Carregando />;
  const cartoes = faturas.data?.cards ?? [];

  return (
    <>
      <header className="topo"><h1>Cartões</h1></header>
      <Erro erro={faturas.error} />
      {cartoes.length === 0 && (
        <div className="bloco">
          <p className="vazio">Nenhum cartão cadastrado. Se você usa cartão de crédito, adicione em Ajustes.</p>
          <div className="linha"><Link className="link" to="/ajustes">Ir para Ajustes ›</Link></div>
        </div>
      )}
      {cartoes.map((c) => {
        const atual = c.current;
        const proxima = c.next;
        const aberta = atual && atual.remaining > 0.004;
        return (
          <section className="bloco" key={c.card_id} style={{ paddingBottom: 12 }}>
            <div className="cartao-topo"><h3>💳 {c.name}</h3></div>
            {atual ? (
              <>
                <p className="pequeno" style={{ marginTop: 8 }}>Fatura de {nomeDoMes(atual.month)}</p>
                <div className="grande">{reais(aberta ? atual.remaining : atual.total)}</div>
                <p className={`pequeno`} style={atual.status === "atrasada" ? { color: "var(--vermelho)", fontWeight: 600 } : undefined}>
                  {aberta
                    ? `${atual.status === "atrasada" ? "Venceu" : "Vence"} ${quando(atual.due_date)}${atual.paid > 0 ? ` · já pagou ${reais(atual.paid)} de ${reais(atual.total)}` : ""}`
                    : atual.total > 0 ? "Paga ✓" : "Sem compras nesta fatura"}
                </p>
                <div className="acoes" style={{ marginTop: 12 }}>
                  <button className="botao claro" onClick={() => setVer(atual)}>Ver compras</button>
                  {aberta && !somenteLeitura && <button className="botao verde" onClick={() => setPagar(atual)}>Pagar fatura</button>}
                </div>
              </>
            ) : <p className="vazio">Nenhuma fatura vencendo este mês.</p>}
            {proxima && proxima.total > 0 && (
              <button className="linha clicavel" style={{ marginTop: 10 }} onClick={() => setVer(proxima)}>
                <span className="meio">
                  <div className="titulo">Próxima fatura</div>
                  <div className="info">fecha {diaMes(proxima.closing_date)} · vence {diaMes(proxima.due_date)}</div>
                </span>
                <span className="valor">{reais(proxima.total)} ›</span>
              </button>
            )}
          </section>
        );
      })}

      {pagar && (
        <Pagar receber={false} contas={contas} aoFechar={() => setPagar(null)} item={{
          chave: `fatura:${pagar.id}`, tipo: "fatura", descricao: `fatura ${pagar.card_name}`, valor: pagar.remaining,
          vence: pagar.due_date, atrasada: pagar.status === "atrasada", icone: null, invoice_id: pagar.id,
          commitment_id: null, commitment_no: null,
        }} />
      )}
      {ver && <Compras fatura={ver} aoFechar={() => setVer(null)} />}
    </>
  );
}

function Compras({ fatura, aoFechar }: { fatura: Fatura; aoFechar: () => void }) {
  const d = useQuery({ queryKey: ["fatura", fatura.id], queryFn: () => api.fatura(fatura.id) });
  return (
    <Folha titulo={`${fatura.card_name} · ${nomeDoMes(fatura.month)}`} aoFechar={aoFechar}>
      <p className="pequeno" style={{ marginBottom: 8 }}>Fecha {diaMes(fatura.closing_date)} · vence {diaMes(fatura.due_date)} · total {reais(fatura.total)}</p>
      {d.isLoading && <Carregando />}
      <Erro erro={d.error} />
      {d.data && d.data.items.length === 0 && <p className="vazio">Nenhuma compra nesta fatura.</p>}
      {d.data?.items.map((i) => (
        <div className="linha" key={i.transaction_id}>
          <span className="icone" aria-hidden>{i.icon}</span>
          <span className="meio">
            <div className="titulo">{i.description}</div>
            <div className="info">{diaMes(i.date)}{i.installments ? ` · parcela ${i.installment_no}/${i.installments}` : ""}</div>
          </span>
          <span className="valor">{reais(i.amount)}</span>
        </div>
      ))}
    </Folha>
  );
}
