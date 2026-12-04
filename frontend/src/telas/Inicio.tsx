// Início: quanto tenho, o que falta pagar e receber, e quanto vai sobrar.

import { useState } from "react";
import { Link } from "react-router-dom";
import type { Inicio as DadosInicio, ItemDoMes } from "../api";
import { nomeDoMes, quando, reais } from "../dinheiro";
import { Folha } from "../partes/comum";
import { Pagar } from "../partes/Pagar";

export function Inicio({ d, nome }: { d: DadosInicio; nome: string }) {
  const [pagando, setPagando] = useState<{ item: ItemDoMes; receber: boolean } | null>(null);
  const [verContas, setVerContas] = useState(false);
  const ro = d.somente_leitura;

  return (
    <>
      <header className="topo">
        <h1>{nome ? `Olá, ${nome}` : "Olá"}</h1>
        <span className="sub" style={{ textTransform: "capitalize" }}>{nomeDoMes(d.mes)}</span>
      </header>

      {ro && <div className="aviso">Esta é a conta de demonstração: dá para olhar, mas não para mudar.</div>}

      <section className="heroi">
        <div className="rotulo">Você tem</div>
        {d.saldo === null
          ? <div className="valor" style={{ fontSize: 26 }}>Saldo não informado</div>
          : <div className={`valor${d.saldo < 0 ? " negativo" : ""}`}>{reais(d.saldo)}</div>}
        <div className="detalhe">
          {d.contas.length > 0 ? (
            <button className="link" onClick={() => setVerContas(true)}>
              {d.contas.length === 1 ? `na conta ${d.contas[0].nome}` : `somando ${d.contas.length} contas`} ›
            </button>
          ) : "Nenhuma conta cadastrada ainda."}
        </div>
      </section>

      {d.saldo !== null && (
        <section className="bloco conta-mes" aria-label="Até o fim do mês">
          <h2>Até o fim do mês</h2>
          <div className="linha"><span className="meio">Vai entrar</span><span className="valor entrada">+ {reais(d.total_a_receber)}</span></div>
          <div className="linha"><span className="meio">Vai sair</span><span className="valor">− {reais(d.total_a_pagar)}</span></div>
          <div className="linha total">
            <span className="meio titulo">Deve sobrar</span>
            <span className={`valor${(d.sobra ?? 0) < 0 ? " saida" : ""}`} style={(d.sobra ?? 0) < 0 ? { color: "var(--vermelho)" } : undefined}>
              {reais(d.sobra)}
            </span>
          </div>
        </section>
      )}

      <section className="bloco" aria-label="Para pagar">
        <h2>Para pagar</h2>
        {d.a_pagar.length === 0 && <p className="vazio">Nada para pagar este mês.</p>}
        {d.a_pagar.map((i) => (
          <Item key={i.chave} item={i} receber={false} acao={ro ? null : "Pagar"} aoTocar={() => setPagando({ item: i, receber: false })} />
        ))}
      </section>

      {d.a_receber.length > 0 && (
        <section className="bloco" aria-label="Para receber">
          <h2>Para receber</h2>
          {d.a_receber.map((i) => (
            <Item key={i.chave} item={i} receber acao={ro ? null : "Recebi"} aoTocar={() => setPagando({ item: i, receber: true })} />
          ))}
        </section>
      )}

      <section className="bloco" aria-label="Neste mês">
        <h2>Neste mês</h2>
        <div className="linha"><span className="meio">Você gastou</span><span className="valor">{reais(d.gasto_no_mes)}</span></div>
        <div className="linha"><span className="meio">Você recebeu</span><span className="valor entrada">{reais(d.recebido_no_mes)}</span></div>
        <div className="linha"><Link className="link" to="/extrato">Ver tudo o que anotei ›</Link></div>
      </section>

      {pagando && <Pagar item={pagando.item} receber={pagando.receber} contas={d.contas} aoFechar={() => setPagando(null)} />}

      {verContas && (
        <Folha titulo="Suas contas" aoFechar={() => setVerContas(false)}>
          {d.contas.map((c) => (
            <div className="linha" key={c.id}>
              <span className="icone" aria-hidden>🏦</span>
              <span className="meio">
                <div className="titulo">{c.nome}</div>
                {c.informado_em && <div className="info">saldo informado em {c.informado_em.split("-").reverse().slice(0, 2).join("/")}</div>}
              </span>
              <span className="valor">{reais(c.saldo)}</span>
            </div>
          ))}
          <p className="pequeno" style={{ margin: "12px 0" }}>
            O saldo anda sozinho com o que você anota. Se não bater com o banco, corrija em Ajustes.
          </p>
          <Link className="botao claro cheio" to="/ajustes" onClick={() => setVerContas(false)}>Ir para Ajustes</Link>
        </Folha>
      )}
    </>
  );
}

function Item({ item, receber, acao, aoTocar }: { item: ItemDoMes; receber: boolean; acao: string | null; aoTocar: () => void }) {
  const texto = receber ? (item.atrasada ? `era para ${quando(item.vence)}` : `previsto para ${quando(item.vence)}`)
    : item.atrasada ? `venceu ${quando(item.vence)}` : `vence ${quando(item.vence)}`;
  return (
    <div className="linha">
      <span className="icone" aria-hidden>{item.tipo === "fatura" ? "💳" : item.icone || "📅"}</span>
      <span className="meio">
        <div className="titulo">{item.descricao}</div>
        <div className={`info${item.atrasada ? " atraso" : ""}`}>
          {texto} · {reais(item.valor)}
        </div>
      </span>
      {acao && <button className="mini" onClick={aoTocar}>{acao}</button>}
    </div>
  );
}
