"""Resumo canônico de caixa livre. A UI apenas formata estes totais.

Saldo calculado já contém movimentos realizados posteriores à observação.
Somente obrigações ainda abertas entram no futuro; cartão entra por fatura.
Sobra confirmada, impacto a conferir e sobra estimada vêm de app/dominio/sobra.py,
o mesmo cálculo do Planejamento.
"""
from app import planejamento
from app.cartao import limites_do_mes
from app.dominio import investimentos, sobra
from app.dominio.contas import dia_local
from app.dominio.dinheiro import arredondar, centavos, dec, soma_ao_centavo
from app.escopo import consulta
from app.models import AccountBalanceSnapshot, AssetSnapshot, Category, CategoryType, Transaction


def resumo(session, dono, year, month):
    hoje = planejamento.hoje()
    passado = (year, month) < (hoje.year, hoje.month)
    inicio, fim = limites_do_mes(year, month)
    plano = planejamento.planejar(session, dono, (year, month), agora=inicio if passado else hoje)
    mes = plano.months[-1]
    # Sobra confirmada, impacto a conferir e estimada: o mesmo cálculo que o
    # Planejamento mostra (app/dominio/sobra.py). Aqui só se lê.
    a = sobra.analisar(session, dono, plano, mes, passado=passado)
    tipos = {c.id: c.type for c in session.exec(consulta(Category, dono)).all()}
    pagos = [t for t in session.exec(consulta(Transaction, dono).where(Transaction.date >= inicio,
             Transaction.date < fim, Transaction.amount_paid.is_not(None))).all()
             if tipos.get(t.category_id) == CategoryType.EXPENSE and t.payment_method != "credit"
             and t.purchase_id is None]
    conhecidas = a.conhecidas
    fluxo = investimentos.resumo(session, dono, year, month)
    emergency = session.exec(consulta(AssetSnapshot, dono).where(
        AssetSnapshot.year == year, AssetSnapshot.month == month,
        AssetSnapshot.purpose == "emergency_reserve")).all()
    adjustments = session.exec(consulta(AccountBalanceSnapshot, dono).where(
        AccountBalanceSnapshot.accepted_difference.is_not(None))).all()
    adjustments = [s for s in adjustments if dia_local(s.observed_at).year == year
                   and dia_local(s.observed_at).month == month]
    # Política única (dominio/dinheiro.py): cada valor ao centavo, somas e
    # diferenças exatas, comparação em centavos.
    earmarked = arredondar(soma_ao_centavo(r.amount for r in mes.reserves if r.source == "reserva"))
    money = arredondar(soma_ao_centavo(c.value for c in conhecidas)) if conhecidas and not a.sobreposto else None
    nonzero = [c for c in conhecidas if centavos(c.value) != 0]
    reference = nonzero[0] if len(nonzero) == 1 and nonzero[0].quality == "reconciliado" else None
    return {
        "plan": plano, "month": mes,
        "sobra": a.sobra,
        "money_now": money,
        "bank_observation": {"name": reference.name, "date": reference.observed_on} if reference else None,
        "emergency_reserve": arredondar(soma_ao_centavo(s.value for s in emergency)) if emergency else None,
        "earmarked": earmarked,
        "unassigned": arredondar(dec(money) - dec(earmarked)) if money is not None else None,
        "balance_adjustments": [{"id": s.id, "description": "Saldo de ajuste", "amount": arredondar(s.accepted_difference),
                                  "date": dia_local(s.observed_at)} for s in adjustments],
        "balance_pending": a.pendente or a.old_observation,
        "balance_kind": "calculado" if any(c.quality == "calculado" for c in conhecidas) else "observado",
        "balance_date": min((c.observed_on for c in conhecidas if c.observed_on), default=None),
        "balance_stale": plano.balance_warning.desatualizado or a.old_observation,
        # Só o confirmado; entrada estimada fica em `sobra.pending_items`.
        "to_receive": arredondar(soma_ao_centavo(
            i.remaining for i in mes.items if i.direction == "entrada"
            and i.category_type != CategoryType.INVESTMENT and i.certainty != "estimado")),
        "to_pay": arredondar(soma_ao_centavo(i.remaining for i in a.devidas)),
        "to_check": arredondar(dec(a.valor_revisao) + soma_ao_centavo(i.remaining for i in a.estimadas)),
        "contributed": fluxo.contributed, "redeemed": fluxo.redeemed,
        # O mesmo número da linha "A investir" da sobra e dos próximos meses.
        "to_invest": mes.invest,
        # Compatibilidade: `projected` é a sobra confirmada.
        "projected": a.sobra.confirmed,
        "empty": a.empty, "invoices_unknown": a.unknown,
        "partial": a.sobra.partial, "reasons": a.sobra.reasons,
        "due": a.devidas, "estimated": a.estimadas, "review": a.revisar,
        "paid_cash_ids": [t.id for t in pagos],
    }
