// O começo, em 3 passos: onde está o dinheiro, cartões, contas do mês.
// Nada é gravado até o fim; no fim, tudo vai de uma vez.

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, type Comeco } from "../api";
import { deCentavos, lerCentavos } from "../dinheiro";
import { Chip, Dia, Erro, Texto, ValorPequeno } from "../partes/comum";

interface ContaRasc { nome: string; saldo: string }
interface CartaoRasc { nome: string; fecha: string; vence: string }
interface FixaRasc { descricao: string; valor: string; dia: string; tipo: "pagar" | "receber" }

const BANCOS = ["Nubank", "Dinheiro vivo", "Itaú", "Bradesco", "Banco do Brasil", "Caixa", "Santander", "Inter", "Mercado Pago", "C6"];
const FIXAS_PAGAR = ["Aluguel", "Condomínio", "Luz", "Água", "Internet", "Celular", "Academia", "Escola"];

export function Comecar({ nome, existentes = [] }: { nome: string; existentes?: string[] }) {
  const qc = useQueryClient();
  const [passo, setPasso] = useState(0);
  // Contas que já existem (sem saldo) vêm preenchidas: só falta dizer quanto tem.
  const [contas, setContas] = useState<ContaRasc[]>(
    existentes.length ? existentes.map((n) => ({ nome: n, saldo: "" })) : [{ nome: "", saldo: "" }]);
  const [cartoes, setCartoes] = useState<CartaoRasc[]>([]);
  const [fixas, setFixas] = useState<FixaRasc[]>([]);
  const [erro, setErro] = useState<string | null>(null);

  const mudarConta = (i: number, p: Partial<ContaRasc>) => setContas(contas.map((c, j) => (j === i ? { ...c, ...p } : c)));
  const mudarCartao = (i: number, p: Partial<CartaoRasc>) => setCartoes(cartoes.map((c, j) => (j === i ? { ...c, ...p } : c)));
  const mudarFixa = (i: number, p: Partial<FixaRasc>) => setFixas(fixas.map((c, j) => (j === i ? { ...c, ...p } : c)));

  function conferir(): string | null {
    if (passo === 0) {
      const preenchidas = contas.filter((c) => c.nome.trim() || c.saldo.trim());
      if (!preenchidas.length) return "Coloque pelo menos uma conta.";
      for (const c of preenchidas) {
        if (!c.nome.trim()) return "Dê um nome para cada conta.";
        if (lerCentavos(c.saldo || "0") === null) return `O saldo de ${c.nome} não é um valor.`;
      }
    }
    if (passo === 1) {
      for (const c of cartoes) {
        if (!c.nome.trim()) return "Dê um nome para cada cartão.";
        const f = Number(c.fecha), v = Number(c.vence);
        if (!(f >= 1 && f <= 31 && v >= 1 && v <= 31)) return `Confira os dias do cartão ${c.nome}.`;
      }
    }
    if (passo === 2) {
      for (const f of fixas) {
        if (!f.descricao.trim()) return "Dê um nome para cada conta do mês.";
        const c = lerCentavos(f.valor);
        if (!c || c <= 0) return `Coloque o valor de ${f.descricao}.`;
        const d = Number(f.dia);
        if (!(d >= 1 && d <= 31)) return `Coloque o dia de ${f.descricao}.`;
      }
    }
    return null;
  }

  const concluir = useMutation({
    mutationFn: () => {
      const dados: Comeco = {
        contas: contas.filter((c) => c.nome.trim()).map((c) => ({ nome: c.nome.trim(), saldo: deCentavos(lerCentavos(c.saldo || "0") ?? 0) })),
        cartoes: cartoes.map((c) => ({ nome: c.nome.trim(), fecha: Number(c.fecha), vence: Number(c.vence) })),
        fixas: fixas.map((f) => ({ descricao: f.descricao.trim(), valor: deCentavos(lerCentavos(f.valor) ?? 0), dia: Number(f.dia), tipo: f.tipo })),
      };
      return api.comecar(dados);
    },
    onSuccess: () => qc.invalidateQueries(),
  });

  function avancar() {
    const e = conferir();
    setErro(e);
    if (e) return;
    if (passo < 2) {
      setPasso(passo + 1);
      window.scrollTo(0, 0);
    } else concluir.mutate();
  }

  return (
    <div className="app comecar">
      <div className="passos" aria-label={`Passo ${passo + 1} de 3`}>
        {[0, 1, 2].map((i) => <i key={i} className={i <= passo ? "feito" : ""} />)}
      </div>

      {passo === 0 && (
        <>
          <h1>{nome ? `Oi, ${nome}! ` : ""}Onde está seu dinheiro?</h1>
          <p className="explica">Coloque cada conta e quanto tem nela <strong>hoje</strong>. Olhe no app do banco. Dinheiro vivo também conta.</p>
          {contas.map((c, i) => (
            <div className="item-lista" key={i}>
              {contas.length > 1 && <button className="tirar" aria-label="Tirar" onClick={() => setContas(contas.filter((_, j) => j !== i))}>✕</button>}
              <Texto rotulo="Nome da conta" valor={c.nome} mudar={(v) => mudarConta(i, { nome: v })} placeholder="ex.: Nubank" />
              {!c.nome && (
                <div className="chips" style={{ marginTop: -6, marginBottom: 14 }}>
                  {BANCOS.filter((b) => !contas.some((x) => x.nome === b)).slice(0, 6).map((b) => (
                    <Chip key={b} onClick={() => mudarConta(i, { nome: b })}>{b}</Chip>
                  ))}
                </div>
              )}
              <ValorPequeno rotulo="Quanto tem hoje?" valor={c.saldo} mudar={(v) => mudarConta(i, { saldo: v })} />
            </div>
          ))}
          <button className="botao claro cheio" onClick={() => setContas([...contas, { nome: "", saldo: "" }])}>+ Outra conta</button>
        </>
      )}

      {passo === 1 && (
        <>
          <h1>Você usa cartão de crédito?</h1>
          <p className="explica">O que você compra no cartão vai para a fatura. O app avisa quando ela vence. Os dias estão no app do cartão.</p>
          {cartoes.map((c, i) => (
            <div className="item-lista" key={i}>
              <button className="tirar" aria-label="Tirar" onClick={() => setCartoes(cartoes.filter((_, j) => j !== i))}>✕</button>
              <Texto rotulo="Nome do cartão" valor={c.nome} mudar={(v) => mudarCartao(i, { nome: v })} placeholder="ex.: Nubank" />
              <div className="dupla">
                <Dia rotulo="Fecha no dia" valor={c.fecha} mudar={(v) => mudarCartao(i, { fecha: v })} />
                <Dia rotulo="Vence no dia" valor={c.vence} mudar={(v) => mudarCartao(i, { vence: v })} />
              </div>
            </div>
          ))}
          <button className="botao claro cheio" onClick={() => setCartoes([...cartoes, { nome: "", fecha: "", vence: "" }])}>
            + {cartoes.length ? "Outro cartão" : "Adicionar cartão"}
          </button>
        </>
      )}

      {passo === 2 && (
        <>
          <h1>Contas que se repetem todo mês</h1>
          <p className="explica">O que você recebe e o que você paga todo mês. O app lembra você e mostra quanto vai sobrar. Pode pular e fazer depois.</p>
          {fixas.map((f, i) => (
            <div className="item-lista" key={i}>
              <button className="tirar" aria-label="Tirar" onClick={() => setFixas(fixas.filter((_, j) => j !== i))}>✕</button>
              <div className="alternar" style={{ marginBottom: 12 }}>
                <button className={f.tipo === "receber" ? "sim" : ""} onClick={() => mudarFixa(i, { tipo: "receber" })}>Eu recebo</button>
                <button className={f.tipo === "pagar" ? "sim" : ""} onClick={() => mudarFixa(i, { tipo: "pagar" })}>Eu pago</button>
              </div>
              <Texto rotulo="O que é" valor={f.descricao} mudar={(v) => mudarFixa(i, { descricao: v })}
                placeholder={f.tipo === "receber" ? "ex.: Salário" : "ex.: Aluguel"} />
              <div className="trio">
                <ValorPequeno rotulo="Valor" valor={f.valor} mudar={(v) => mudarFixa(i, { valor: v })} />
                <Dia rotulo="Todo dia" valor={f.dia} mudar={(v) => mudarFixa(i, { dia: v })} />
              </div>
            </div>
          ))}
          <div className="chips" style={{ marginBottom: 12 }}>
            {!fixas.some((f) => f.descricao === "Salário") && (
              <Chip onClick={() => setFixas([...fixas, { descricao: "Salário", valor: "", dia: "", tipo: "receber" }])}>+ Salário</Chip>
            )}
            {FIXAS_PAGAR.filter((n) => !fixas.some((f) => f.descricao === n)).map((n) => (
              <Chip key={n} onClick={() => setFixas([...fixas, { descricao: n, valor: "", dia: "", tipo: "pagar" }])}>+ {n}</Chip>
            ))}
            <Chip pontilhado onClick={() => setFixas([...fixas, { descricao: "", valor: "", dia: "", tipo: "pagar" }])}>+ Outra</Chip>
          </div>
        </>
      )}

      <div className="rodape-fixo">
        {erro && <div className="erro" role="alert">{erro}</div>}
        <Erro erro={concluir.error} />
        <div className="acoes">
          {passo > 0 && <button className="botao claro" onClick={() => { setErro(null); setPasso(passo - 1); }}>Voltar</button>}
          <button className="botao verde" disabled={concluir.isPending} onClick={avancar}>
            {passo === 0 ? "Continuar" : passo === 1 ? (cartoes.length ? "Continuar" : "Não uso cartão") :
              concluir.isPending ? "Preparando…" : fixas.length ? "Pronto, começar" : "Pular e começar"}
          </button>
        </div>
      </div>
    </div>
  );
}
