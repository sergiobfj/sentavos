// "Pagar" / "Recebi" de um item do mês: fatura do cartão ou conta fixa.
// Um toque: o valor já vem preenchido, só escolhe de qual conta saiu.

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, type ContaComSaldo, type ItemDoMes } from "../api";
import { deCentavos, diaMes, lerCentavos, paraCampo, reais } from "../dinheiro";
import { CampoValor, Chip, Erro, Folha } from "./comum";

export function Pagar({ item, receber, contas, aoFechar }:
  { item: ItemDoMes; receber: boolean; contas: ContaComSaldo[]; aoFechar: () => void }) {
  const qc = useQueryClient();
  const [valor, setValor] = useState(paraCampo(item.valor));
  const [conta, setConta] = useState<number | null>(contas[0]?.id ?? null);

  const confirmar = useMutation({
    mutationFn: async () => {
      const c = lerCentavos(valor);
      if (!c || c <= 0) throw new Error("Digite o valor.");
      if (!conta) throw new Error(receber ? "Escolha onde o dinheiro caiu." : "Escolha de qual conta saiu.");
      if (item.tipo === "fatura" && item.invoice_id) await api.pagarFatura(item.invoice_id, deCentavos(c), conta);
      else if (item.commitment_id && item.commitment_no) await api.pagarContaFixa(item.commitment_id, item.commitment_no, deCentavos(c), conta);
      else throw new Error("Este item não pode ser pago por aqui.");
    },
    onSuccess: () => {
      qc.invalidateQueries();
      aoFechar();
    },
  });

  return (
    <Folha titulo={receber ? `Recebi: ${item.descricao}` : `Pagar ${item.descricao}`} aoFechar={aoFechar}>
      <p className="pequeno" style={{ marginBottom: 14 }}>
        {item.atrasada ? "Venceu" : receber ? "Previsto para" : "Vence"} {diaMes(item.vence)} · {reais(item.valor)}
      </p>
      <CampoValor valor={valor} mudar={setValor} rotulo={receber ? "Quanto recebeu?" : "Quanto pagou?"} />
      <div className="campo">
        <span className="nome">{receber ? "Caiu em" : "Pagou com"}</span>
        <div className="chips">
          {contas.map((c) => (
            <Chip key={c.id} sim={conta === c.id} onClick={() => setConta(c.id)}>🏦 {c.nome}</Chip>
          ))}
        </div>
      </div>
      <Erro erro={confirmar.error} />
      <button className="botao cheio verde" disabled={confirmar.isPending} onClick={() => confirmar.mutate()}>
        {confirmar.isPending ? "Salvando…" : receber ? "Confirmar que recebi" : "Confirmar pagamento"}
      </button>
    </Folha>
  );
}
