// Extrato: tudo o que foi anotado no mês, por dia. Tocar mostra o detalhe e permite apagar.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Categoria, type Lancamento } from "../api";
import { dataLocal, nomeDoMes, reais } from "../dinheiro";
import { Carregando, Erro, Folha } from "../partes/comum";

export function Extrato({ hoje, somenteLeitura }: { hoje: { ano: number; mes: number }; somenteLeitura: boolean }) {
  const [mes, setMes] = useState(hoje);
  const [aberto, setAberto] = useState<Lancamento | null>(null);
  const lista = useQuery({ queryKey: ["lancamentos", mes.ano, mes.mes], queryFn: () => api.lancamentos(mes.ano, mes.mes) });
  const resumo = useQuery({ queryKey: ["inicio", mes.ano, mes.mes], queryFn: () => api.inicio(mes.ano, mes.mes) });
  const categorias = useQuery({ queryKey: ["categorias"], queryFn: api.categorias });
  const porId = new Map((categorias.data ?? []).map((c) => [c.id, c]));

  const andar = (passo: number) => {
    const i = mes.ano * 12 + (mes.mes - 1) + passo;
    setMes({ ano: Math.floor(i / 12), mes: (i % 12) + 1 });
  };
  const ehFuturo = mes.ano * 12 + mes.mes >= hoje.ano * 12 + hoje.mes;

  // Só o que aconteceu: previsto sem pagamento fica fora do extrato.
  const feitos = (lista.data ?? []).filter((t) => t.amount_paid !== null)
    .sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : b.id - a.id));
  const dias = new Map<string, Lancamento[]>();
  for (const t of feitos) dias.set(t.date, [...(dias.get(t.date) ?? []), t]);

  return (
    <>
      <div className="mes-seletor">
        <button onClick={() => andar(-1)} aria-label="Mês anterior">‹</button>
        <strong>{nomeDoMes(mes.mes)} {mes.ano !== hoje.ano ? mes.ano : ""}</strong>
        <button onClick={() => andar(1)} aria-label="Próximo mês" disabled={ehFuturo} style={ehFuturo ? { opacity: 0.3 } : undefined}>›</button>
      </div>

      <section className="bloco conta-mes">
        <div className="linha"><span className="meio">Gastou</span><span className="valor">{reais(resumo.data?.gasto_no_mes)}</span></div>
        <div className="linha"><span className="meio">Recebeu</span><span className="valor entrada">{reais(resumo.data?.recebido_no_mes)}</span></div>
      </section>

      {lista.isLoading && <Carregando />}
      <Erro erro={lista.error} />
      {!lista.isLoading && feitos.length === 0 && <p className="vazio">Nada anotado neste mês.</p>}

      {[...dias.entries()].map(([dia, itens]) => (
        <div key={dia}>
          <div className="dia">{rotuloDoDia(dia)}</div>
          <div className="bloco">
            {itens.map((t) => <Linha key={t.id} t={t} cat={porId.get(t.category_id)} aoTocar={() => setAberto(t)} />)}
          </div>
        </div>
      ))}

      {aberto && <Detalhe t={aberto} cat={porId.get(aberto.category_id)} somenteLeitura={somenteLeitura} aoFechar={() => setAberto(null)} />}
    </>
  );
}

function rotuloDoDia(iso: string): string {
  const t = dataLocal(iso).toLocaleDateString("pt-BR", { weekday: "long", day: "2-digit", month: "2-digit" });
  return t.charAt(0).toUpperCase() + t.slice(1).toLowerCase();
}

function origem(t: Lancamento): string {
  if (t.purchase_id) return `${t.card_name ?? "Cartão"}${t.installments && t.installments > 1 ? ` · parcela ${t.installment_no}/${t.installments}` : ""}`;
  return t.account_name ?? "conta não informada";
}

function Linha({ t, cat, aoTocar }: { t: Lancamento; cat?: Categoria; aoTocar: () => void }) {
  const entrada = cat?.type === "income";
  return (
    <button className="linha clicavel" onClick={aoTocar}>
      <span className="icone" aria-hidden>{cat?.icon ?? "•"}</span>
      <span className="meio">
        <div className="titulo">{t.description}</div>
        <div className="info">{cat && cat.name !== t.description ? `${cat.name} · ` : ""}{origem(t)}</div>
      </span>
      <span className={`valor ${entrada ? "entrada" : ""}`}>{entrada ? "+ " : "− "}{reais(t.amount_paid)}</span>
    </button>
  );
}

function Detalhe({ t, cat, somenteLeitura, aoFechar }: { t: Lancamento; cat?: Categoria; somenteLeitura: boolean; aoFechar: () => void }) {
  const qc = useQueryClient();
  const [confirmar, setConfirmar] = useState(false);
  const compra = t.purchase_id !== null;
  const apagar = useMutation({
    mutationFn: () => (compra ? api.apagarCompra(t.purchase_id!) : api.apagarLancamento(t.id)),
    onSuccess: () => {
      qc.invalidateQueries();
      aoFechar();
    },
  });
  return (
    <Folha titulo={t.description} aoFechar={aoFechar}>
      <div className="grande" style={{ marginBottom: 6 }}>{reais(t.amount_paid)}</div>
      <p className="pequeno" style={{ marginBottom: 16 }}>
        {cat?.icon} {cat?.name} · {dataLocal(t.date).toLocaleDateString("pt-BR")} · {origem(t)}
      </p>
      {compra && t.installments && t.installments > 1 && (
        <div className="aviso">Compra parcelada de {reais(t.purchase_total)} em {t.installments}x. Apagar tira todas as parcelas.</div>
      )}
      {t.commitment_id && <div className="aviso">Este é o pagamento de uma conta fixa. Apagar faz ela voltar para “Para pagar”.</div>}
      <Erro erro={apagar.error} />
      {!somenteLeitura && (confirmar ? (
        <div className="acoes">
          <button className="botao claro" onClick={() => setConfirmar(false)}>Cancelar</button>
          <button className="botao perigo" disabled={apagar.isPending} onClick={() => apagar.mutate()}>
            {apagar.isPending ? "Apagando…" : compra ? "Apagar a compra" : "Apagar"}
          </button>
        </div>
      ) : (
        <button className="botao perigo cheio" onClick={() => setConfirmar(true)}>Apagar</button>
      ))}
    </Folha>
  );
}
