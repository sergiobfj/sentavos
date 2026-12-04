import { Link } from "react-router-dom";
import { formatDiaMes, formatMoney } from "../../lib/format";
import type { SobraDoMes } from "../../lib/tiposPlanejamento";

/** A conta da sobra, igual no Meu mês e no Planejamento.
 *
 *  Nenhuma soma aqui: as linhas, os itens a conferir e os três totais vêm do
 *  backend (app/dominio/sobra.py). A tela só escolhe o que mostrar — linha
 *  zerada de resgate, aporte ou reserva não aparece. */

const SEMPRE = new Set(["opening", "income", "expense"]);

function sinal(v: number | null, inicial: boolean) {
  if (inicial || v == null) return "";
  return v < 0 ? "−" : "+";
}

function valor(v: number | null) {
  return v == null ? "—" : formatMoney(Math.abs(v));
}

export default function SobraCalculo({ sobra, onContas }: { sobra: SobraDoMes; onContas?: () => void }) {
  const linhas = sobra.lines.filter((l) => SEMPRE.has(l.key) || Math.abs(l.amount ?? 0) > 0.005);
  const aConferir = sobra.pending_items.length > 0 || Math.abs(sobra.pending_impact) > 0.005;
  const fora = sobra.review_outside;
  return (
    <>
      <ul className="conta-plano">
        {linhas.map((l) => (
          <li key={l.key}>
            <span className="op" aria-hidden>{sinal(l.amount, l.key === "opening")}</span>
            <span className="rot">
              {l.label}
              {l.key === "opening" && onContas && (
                <small><button type="button" className="link-inline" onClick={onContas}>editar contas</button></small>
              )}
            </span>
            <b className="v tnum">{valor(l.amount)}</b>
          </li>
        ))}
        <li className="total">
          <span className="op">=</span>
          <span className="rot">Sobra confirmada<small>só entradas e saídas confirmadas</small></span>
          <b className="v tnum">{sobra.confirmed == null ? "—" : formatMoney(sobra.confirmed)}</b>
        </li>
      </ul>

      {aConferir && (
        <>
          <p className="rotulo-secao">A conferir</p>
          <ul className="conta-plano">
            {sobra.pending_items.map((i) => (
              <li key={i.key}>
                <span className="op" aria-hidden>{i.amount < 0 ? "−" : "+"}</span>
                <span className="rot">
                  {i.description}
                  <small>{i.direction === "entrada" ? "Entrada estimada" : "Saída estimada"} · {formatDiaMes(i.date)}</small>
                </span>
                <b className="v tnum">{formatMoney(Math.abs(i.amount))}</b>
              </li>
            ))}
            {Math.abs(sobra.pending_reserved) > 0.005 && (
              <li>
                <span className="op" aria-hidden>{sobra.pending_reserved < 0 ? "−" : "+"}</span>
                <span className="rot">Já reservado para estes itens</span>
                <b className="v tnum">{formatMoney(Math.abs(sobra.pending_reserved))}</b>
              </li>
            )}
            <li className="parcial">
              <span className="op">=</span>
              <span className="rot">Impacto a conferir</span>
              <b className="v tnum">{sinal(sobra.pending_impact, false)}{formatMoney(Math.abs(sobra.pending_impact))}</b>
            </li>
            <li className="total">
              <span className="op">=</span>
              <span className="rot">Sobra estimada<small>estimativa: confirmada + itens a conferir</small></span>
              <b className="v tnum">{sobra.estimated == null ? "—" : formatMoney(sobra.estimated)}</b>
            </li>
          </ul>
        </>
      )}

      {fora.count > 0 && (
        <p className="nota">
          {fora.count === 1 ? "1 item" : `${fora.count} itens`} da conferência
          {fora.amount > 0.005 ? ` (${formatMoney(fora.amount)})` : ""} fica{fora.count === 1 ? "" : "m"} fora destas
          contas até ser{fora.count === 1 ? "" : "em"} confirmado{fora.count === 1 ? "" : "s"}.{" "}
          <Link to="/contas-a-pagar">Ver ›</Link>
        </p>
      )}
      {sobra.reasons.map((r) => <p className="nota" key={r}>{r}</p>)}
    </>
  );
}

/** Uma linha curta para o herói: "A conferir −R$ 99,90 · estimada R$ 1.423,72". */
export function resumoAConferir(sobra: SobraDoMes): string | null {
  if (Math.abs(sobra.pending_impact) <= 0.005) return null;
  const impacto = `${sobra.pending_impact < 0 ? "−" : "+"}${formatMoney(Math.abs(sobra.pending_impact))}`;
  return sobra.estimated == null
    ? `A conferir ${impacto}`
    : `A conferir ${impacto} · estimada ${formatMoney(sobra.estimated)}`;
}
