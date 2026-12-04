"""Rotas de cartão, compra, fatura e pagamento.

Ficam fora do `main.py` por tamanho — são quase quinhentas linhas, e o main já
tinha oitocentas. O que NÃO pode ficar fora é a proteção: este router nasce com
`Depends(require_user)` igual ao de lá, então rota nova aqui também nasce
fechada. Se um dia alguém criar um terceiro router sem essa linha, o
`test_isolamento.py` quebra — é ele, e não o comentário, que garante isto.

## As três recusas que este arquivo faz de propósito

Um app de dinheiro erra melhor recusando do que adivinhando. Aqui:

  - **parcela não se edita nem se apaga sozinha**. Apagar a 2 de 3 deixaria uma
    compra de R$ 900 valendo R$ 600 sem ninguém ter decidido isso. A operação é
    na compra inteira.
  - **compra com fatura paga não muda de valor, de parcelas nem de cartão**.
    Mudar reescreveria uma fatura que já foi cobrada e paga — o extrato do banco
    não se reescreve junto.
  - **pagamento maior que o restante é recusado**. Quase sempre é dedo errado, e
    o custo de recusar é digitar de novo.

A reconciliação (`/invoices/{id}/reconciliar`) é a exceção deliberada a essa
última: ali o valor vem de um lançamento antigo e não precisa bater com a fatura
reconstruída.
"""

import datetime as dt
from decimal import Decimal
import math

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session, SQLModel, func, select

from app.auth import exigir_escrita, require_user
from app.cartao import avancar_meses, dividir_em_parcelas, competencia_da_parcela, ciclo_da_parcela, dia_do_mes
from app.database import get_session
from app.dominio import tempo
from app.dominio.auditoria import ator_api, registrar
from app.dominio.contas import conta_valida
from app.dominio.dinheiro import ao_centavo, arredondar, centavos, dec
from app.escopo import buscar, consulta, exigir
from app.faturas import ZERO, em_aberto, fatura_da_parcela, montar, totais_exatos, travar
from app.models import (
    AuditEvent,
    Card,
    CardCreate,
    CardInvoices,
    CardUpdate,
    Category,
    CategoryType,
    Invoice,
    InvoiceCreate,
    InvoiceManual,
    InvoiceDetail,
    InvoiceStatementItem,
    StatementItemRead,
    UnlinkedInvoiceItem,
    InvoiceItem,
    InvoicePayment,
    InvoicePaymentCreate,
    InvoicePaymentRead,
    InvoiceRead,
    InvoicesSummary,
    PaymentMethod,
    Purchase,
    PurchaseCreate,
    PurchaseRead,
    PurchaseUpdate,
    Transaction,
    User,
)

router_cartao = APIRouter(dependencies=[Depends(require_user)])


def hoje() -> dt.date:
    # Dia local (UTC−3): no servidor, `date.today()` virava o dia seguinte às
    # 21h e a fatura ficava "atrasada" três horas antes do vencimento real.
    return tempo.hoje_local()


# ---------- Cartões ----------


@router_cartao.post("/cards")
def criar_cartao(
    dados: CardCreate,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    exigir_escrita(dono)
    nome = dados.name.strip()
    if not nome:
        raise HTTPException(status_code=400, detail="O cartão precisa de um nome.")

    cartao = Card.model_validate(dados, update={"user_id": dono.id, "name": nome})
    session.add(cartao)
    session.commit()
    session.refresh(cartao)
    return cartao


@router_cartao.get("/cards")
def listar_cartoes(
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
    incluir_arquivados: bool = Query(default=False),
):
    """Os cartões ativos. Arquivados só com `incluir_arquivados=1`.

    Mesmo arranjo das categorias: quem chama isto quase sempre é o formulário de
    lançamento, e cartão que você não usa mais não deve aparecer lá — mas
    continua existindo, porque as compras antigas apontam pra ele.
    """
    query = consulta(Card, dono)
    if not incluir_arquivados:
        query = query.where(Card.archived == False)  # noqa: E712
    return session.exec(query.order_by(Card.archived, Card.name)).all()


@router_cartao.patch("/cards/{card_id}")
def atualizar_cartao(
    card_id: int,
    dados: CardUpdate,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Muda o cartão daqui pra frente. As faturas já existentes não se mexem.

    Trocar o dia de fechamento não remonta fatura antiga de propósito: elas
    guardam as próprias datas justamente pra isso. Uma fatura que já foi cobrada
    com o ciclo velho continua sendo o que foi.
    """
    exigir_escrita(dono)
    cartao = exigir(session, Card, card_id, dono, "Cartão")
    mudancas = dados.model_dump(exclude_unset=True)

    # Todo cartão tem finalidade; o nulo só existe nos que vieram de antes dela.
    # Voltar a nulo seria desfazer a classificação sem dizer pra quê.
    if "finalidade" in mudancas and mudancas["finalidade"] is None:
        raise HTTPException(
            status_code=400, detail="Escolha uma finalidade: pessoal, família ou empresa."
        )

    for chave, valor in mudancas.items():
        if chave == "name":
            valor = (valor or "").strip()
            if not valor:
                raise HTTPException(status_code=400, detail="O cartão precisa de um nome.")
        setattr(cartao, chave, valor)
    session.add(cartao)

    if mudancas.get("finalidade") is not None:
        _herdar_finalidade_do_cartao(session, dono, cartao)

    session.commit()
    session.refresh(cartao)
    return cartao


def _herdar_finalidade_do_cartao(session: Session, dono: User, cartao: Card) -> int:
    """As compras SEM finalidade deste cartão recebem a dele, com as parcelas.

    É a transição: as compras lançadas antes de existir finalidade (ou num
    cartão ainda não classificado) passam a ter uma no momento em que o dono
    diz pra que o cartão serve. Compra que já tem finalidade — escolhida à mão
    ou herdada antes — não muda: trocar o uso do cartão hoje não reescreve pra
    que serviu uma compra do ano passado.
    """
    compras = session.exec(
        consulta(Purchase, dono).where(
            Purchase.card_id == cartao.id, Purchase.finalidade.is_(None)
        )
    ).all()
    for compra in compras:
        compra.finalidade = cartao.finalidade
        session.add(compra)
        _descer_finalidade(session, dono, compra)
    return len(compras)


def _descer_finalidade(session: Session, dono: User, compra: Purchase) -> None:
    """Todas as parcelas carregam a finalidade da compra — a mesma, sempre."""
    for parcela in session.exec(
        consulta(Transaction, dono).where(Transaction.purchase_id == compra.id)
    ).all():
        parcela.finalidade = compra.finalidade
        session.add(parcela)


@router_cartao.delete("/cards/{card_id}")
def excluir_cartao(
    card_id: int,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Só apaga cartão sem histórico. Com compra, a saída é arquivar.

    Mesma regra da categoria com lançamento: apagar levaria junto as compras, as
    faturas e os pagamentos — dado que o dono não pediu pra perder.
    """
    exigir_escrita(dono)
    cartao = exigir(session, Card, card_id, dono, "Cartão")

    compras = session.exec(
        select(func.count())
        .select_from(Purchase)
        .where(Purchase.user_id == dono.id, Purchase.card_id == card_id)
    ).one()

    if compras:
        raise HTTPException(
            status_code=409,
            detail=(
                f"'{cartao.name}' tem {compras} compra(s) registrada(s). "
                "Arquive o cartão em vez de apagá-lo — assim o histórico continua de pé."
            ),
        )

    # Faturas vazias podem ter sobrado de uma compra apagada; saem junto.
    for fatura in session.exec(consulta(Invoice, dono).where(Invoice.card_id == card_id)).all():
        session.delete(fatura)
    session.flush()

    session.delete(cartao)
    session.commit()
    return {"message": "Cartão excluído."}


# ---------- Compras ----------


def _categoria_de_despesa(session: Session, dono: User, category_id: int) -> Category:
    categoria = buscar(session, Category, category_id, dono)
    if not categoria:
        raise HTTPException(status_code=400, detail="Category not found")
    if categoria.type != CategoryType.EXPENSE:
        raise HTTPException(
            status_code=400,
            detail=(
                f"'{categoria.name}' é {categoria.type.value}. "
                "Compra no cartão é despesa — receita e investimento não passam por fatura."
            ),
        )
    return categoria


def _faturas_da_compra(session: Session, dono: User, compra: Purchase) -> list[Invoice]:
    ids = {
        t.invoice_id
        for t in session.exec(
            consulta(Transaction, dono).where(Transaction.purchase_id == compra.id)
        ).all()
        if t.invoice_id
    }
    if not ids:
        return []
    return session.exec(consulta(Invoice, dono).where(Invoice.id.in_(ids))).all()


def _parcelas_pagas(session: Session, dono: User, compra: Purchase) -> int:
    """Quantas parcelas desta compra estão em fatura que já recebeu pagamento.

    É o que decide se a compra pode mudar de valor. Basta UMA fatura paga: o
    dinheiro daquela já saiu, e mexer no valor dela criaria uma diferença que o
    extrato do banco não tem."""
    faturas = _faturas_da_compra(session, dono, compra)
    if not faturas:
        return 0

    # `session.exec` com uma coluna só devolve o valor, não uma tupla de um.
    com_pagamento = {
        invoice_id
        for invoice_id in session.exec(
            select(InvoicePayment.invoice_id)
            .where(
                InvoicePayment.user_id == dono.id,
                InvoicePayment.invoice_id.in_([f.id for f in faturas]),
            )
            .distinct()
        ).all()
    }
    if not com_pagamento:
        return 0

    return session.exec(
        select(func.count())
        .select_from(Transaction)
        .where(
            Transaction.user_id == dono.id,
            Transaction.purchase_id == compra.id,
            Transaction.invoice_id.in_(com_pagamento),
        )
    ).one()


def _ainda_existe(session: Session, compra: Purchase) -> Purchase:
    """A compra relida depois da trava: outra requisição pode tê-la mudado ou apagado."""
    relida = session.get(Purchase, compra.id, populate_existing=True)
    if relida is None:
        raise HTTPException(404, "Compra não encontrada: ela foi apagada enquanto esta operação esperava.")
    return relida


def _limpar_faturas_vazias(session: Session, dono: User, faturas: list[Invoice]) -> None:
    """Apaga fatura que ficou sem item nenhum e sem pagamento.

    Uma fatura existe porque uma compra caiu nela. Desfeita a compra, deixá-la
    no banco encheria a aba de Faturas de meses com R$ 0,00 — e "fatura de
    outubro: R$ 0,00" é diferente de "não teve fatura em outubro".
    """
    for fatura in faturas:
        if fatura.reset_on is not None or fatura.manual_total is not None:
            continue
        itens = session.exec(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.user_id == dono.id, Transaction.invoice_id == fatura.id)
        ).one()
        pagamentos = session.exec(
            select(func.count())
            .select_from(InvoicePayment)
            .where(
                InvoicePayment.user_id == dono.id,
                InvoicePayment.invoice_id == fatura.id,
            )
        ).one()
        if not itens and not pagamentos:
            session.delete(fatura)
    session.flush()


def _gerar_parcelas(session: Session, dono: User, compra: Purchase, cartao: Card, planned: bool = False) -> None:
    """Cria as N parcelas da compra, cada uma na sua competência e na sua fatura.

    `amount_paid` recebe o valor da parcela e `amount_planned` fica vazio: a
    parcela é gasto REALIZADO no mês dela, mesmo que o mês ainda não tenha
    chegado. Foi decidido comprando — é isso que parcelar significa.
    """
    valores = dividir_em_parcelas(compra.total_amount, compra.installments)

    for numero, valor in enumerate(valores, start=1):
        if compra.installments_stopped_from and (
            competencia_da_parcela(compra.purchase_date, numero) >= compra.installments_stopped_from
            or ciclo_da_parcela(compra.purchase_date, cartao.closing_day, cartao.due_day, numero)[1] >= compra.installments_stopped_from
        ):
            continue
        fatura = fatura_da_parcela(session, dono, cartao, compra.purchase_date, numero)
        session.add(
            Transaction(
                user_id=dono.id,
                date=competencia_da_parcela(compra.purchase_date, numero),
                description=compra.description,
                amount_planned=valor if planned else None,
                amount_paid=None if planned else valor,
                note=compra.note,
                category_id=compra.category_id,
                expense_class=compra.expense_class,
                finalidade=compra.finalidade,
                payment_method=PaymentMethod.CREDIT,
                purchase_id=compra.id,
                installment_no=numero,
                invoice_id=fatura.id,
            )
        )


def _ler_compra(session: Session, dono: User, compra: Purchase) -> PurchaseRead:
    cartao = buscar(session, Card, compra.card_id, dono)
    categoria = buscar(session, Category, compra.category_id, dono)
    pagas = _parcelas_pagas(session, dono, compra)

    return PurchaseRead(
        # `id`, `user_id` e `created_at` ficam de fora: os dois últimos não
        # existem no modelo de leitura, e o primeiro é passado logo abaixo.
        **compra.model_dump(exclude={"id", "user_id", "created_at", "total_amount"}),
        id=compra.id,
        # Ao centavo, pela mesma regra das parcelas: a soma de
        # `installment_amounts` é sempre este número.
        total_amount=arredondar(compra.total_amount),
        card_name=cartao.name if cartao else "?",
        category_name=categoria.name if categoria else "?",
        color=categoria.color if categoria else "#666",
        icon=categoria.icon if categoria else "•",
        installment_amounts=dividir_em_parcelas(compra.total_amount, compra.installments),
        paid_installments=pagas,
        locked=pagas > 0,
        planned=bool(session.exec(consulta(Transaction, dono).where(Transaction.purchase_id == compra.id, Transaction.amount_paid.is_(None))).first()),
    )


@router_cartao.post("/purchases")
def criar_compra(
    dados: PurchaseCreate,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Uma compra no cartão: vira N parcelas, cada uma na fatura do seu ciclo.

    É rota própria e não `POST /transactions` porque o que entra não é um
    lançamento — é uma compra que *gera* lançamentos, além de descobrir (ou
    criar) as faturas que vão cobrá-los.
    """
    exigir_escrita(dono)

    cartao = buscar(session, Card, dados.card_id, dono)
    if not cartao:
        raise HTTPException(status_code=400, detail="Card not found")
    _categoria_de_despesa(session, dono, dados.category_id)

    if dados.total_amount <= 0:
        raise HTTPException(
            status_code=400, detail="O valor da compra precisa ser maior que zero."
        )
    if not dados.description.strip():
        raise HTTPException(status_code=400, detail="A compra precisa de uma descrição.")

    compra = Purchase.model_validate(
        dados,
        update={
            "user_id": dono.id,
            "description": dados.description.strip(),
            # Sem escolha, a do cartão. Cartão ainda sem finalidade deixa a
            # compra nula, e ela herda quando o cartão for classificado.
            "finalidade": dados.finalidade or cartao.finalidade,
        },
    )
    session.add(compra)
    # Flush pra a compra ter id antes das parcelas apontarem pra ela.
    session.flush()

    _gerar_parcelas(session, dono, compra, cartao, dados.planned)
    session.commit()
    session.refresh(compra)

    return _ler_compra(session, dono, compra)


@router_cartao.get("/purchases/{purchase_id}")
def ver_compra(
    purchase_id: int,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    compra = exigir(session, Purchase, purchase_id, dono, "Compra")
    return _ler_compra(session, dono, compra)


# Os três campos que mexem em dinheiro. Rótulo (descrição, categoria,
# observação) muda sempre; estes só enquanto nada foi pago.
CAMPOS_FINANCEIROS = {"total_amount", "installments", "card_id", "purchase_date"}


@router_cartao.patch("/purchases/{purchase_id}")
def atualizar_compra(
    purchase_id: int,
    dados: PurchaseUpdate,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Edita a compra. Rótulo sempre; dinheiro só antes de qualquer pagamento."""
    exigir_escrita(dono)
    compra = exigir(session, Purchase, purchase_id, dono, "Compra")
    # Antes de conferir "nenhuma fatura paga": senão um pagamento que chega no
    # meio da edição paga uma fatura cujo valor esta edição ainda vai reduzir.
    travar(session, _faturas_da_compra(session, dono, compra))
    compra = _ainda_existe(session, compra)
    mudancas = dados.model_dump(exclude_unset=True)
    for campo in ("total_amount", "installments", "purchase_date", "card_id", "category_id"):
        if campo in mudancas and mudancas[campo] is None:
            raise HTTPException(status_code=400, detail=f"O campo '{campo}' não pode ficar vazio.")
    era_prevista = _ler_compra(session, dono, compra).planned
    prevista = mudancas.pop("planned", era_prevista)
    if prevista is None:
        prevista = era_prevista
    # Confirmar (prevista -> realizada) não muda quanto nenhuma fatura cobra —
    # o total já soma o previsto — e é o que faz a compra virar gasto. Recusar
    # aqui deixava a compra paga sem nunca entrar no gasto do mês. O caminho
    # contrário (realizada -> prevista) tiraria do gasto uma compra já cobrada.
    if prevista and not era_prevista and _parcelas_pagas(session, dono, compra):
        raise HTTPException(409, "A fatura já recebeu pagamento; a compra realizada não pode voltar a ser prevista.")

    mexe_em_dinheiro = {
        chave
        for chave in mudancas
        if chave in CAMPOS_FINANCEIROS and mudancas[chave] != getattr(compra, chave)
    }
    if compra.installments_stopped_from and (mexe_em_dinheiro or prevista != era_prevista):
        raise HTTPException(409, "Compra histórica preservada pelo reinício. Cadastre a nova obrigação separadamente.")

    if mexe_em_dinheiro:
        pagas = _parcelas_pagas(session, dono, compra)
        if pagas:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"'{compra.description}' já tem {pagas} parcela(s) em fatura paga. "
                    "Valor, parcelas, cartão e data não mudam depois do pagamento — "
                    "mudar reescreveria uma fatura que já foi cobrada. "
                    "Dá pra alterar a descrição, a categoria e a observação."
                ),
            )

    if "category_id" in mudancas:
        _categoria_de_despesa(session, dono, mudancas["category_id"])
    if "card_id" in mudancas and not buscar(session, Card, mudancas["card_id"], dono):
        raise HTTPException(status_code=400, detail="Card not found")
    if "total_amount" in mudancas and mudancas["total_amount"] is not None and mudancas["total_amount"] <= 0:
        raise HTTPException(
            status_code=400, detail="O valor da compra precisa ser maior que zero."
        )

    for chave, valor in mudancas.items():
        if chave == "description":
            valor = (valor or "").strip()
            if not valor:
                raise HTTPException(status_code=400, detail="A compra precisa de uma descrição.")
        if chave == "finalidade" and valor is None:
            # "Sem escolha" numa edição é o mesmo que na criação: a do cartão.
            cartao_atual = buscar(session, Card, mudancas.get("card_id") or compra.card_id, dono)
            valor = cartao_atual.finalidade if cartao_atual else None
        setattr(compra, chave, valor)
    session.add(compra)
    session.flush()

    if mexe_em_dinheiro:
        # Refazer, e não remendar: mudar o número de parcelas ou o cartão muda
        # quais faturas cobram o quê, e tentar ajustar linha a linha é onde
        # sobra parcela órfã de uma versão anterior da compra.
        antigas = _faturas_da_compra(session, dono, compra)
        for parcela in session.exec(
            consulta(Transaction, dono).where(Transaction.purchase_id == compra.id)
        ).all():
            session.delete(parcela)
        session.flush()

        cartao = buscar(session, Card, compra.card_id, dono)
        _gerar_parcelas(session, dono, compra, cartao, prevista)
        session.flush()
        _limpar_faturas_vazias(session, dono, antigas)
    else:
        # Rótulo desce pras parcelas: elas é que aparecem na lista do mês.
        for parcela in session.exec(
            consulta(Transaction, dono).where(Transaction.purchase_id == compra.id)
        ).all():
            if prevista != era_prevista:
                valor = parcela.amount_planned if era_prevista else parcela.amount_paid
                parcela.amount_planned = valor if prevista else None
                parcela.amount_paid = None if prevista else valor
            parcela.description = compra.description
            parcela.category_id = compra.category_id
            parcela.note = compra.note
            # Finalidade é rótulo, como a categoria: muda mesmo com fatura
            # paga, porque não mexe em quanto nenhuma fatura cobra.
            if "finalidade" in mudancas:
                parcela.finalidade = compra.finalidade
            parcela.expense_class = compra.expense_class
            session.add(parcela)

    session.commit()
    session.refresh(compra)
    return _ler_compra(session, dono, compra)


@router_cartao.delete("/purchases/{purchase_id}")
def excluir_compra(
    purchase_id: int,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Apaga a compra e todas as suas parcelas. Recusa se alguma já foi paga."""
    exigir_escrita(dono)
    compra = exigir(session, Purchase, purchase_id, dono, "Compra")
    # Mesma razão da edição: apagar reduz o total de faturas que podem estar
    # recebendo pagamento agora.
    travar(session, _faturas_da_compra(session, dono, compra))
    compra = _ainda_existe(session, compra)

    pagas = _parcelas_pagas(session, dono, compra)
    if pagas:
        raise HTTPException(
            status_code=409,
            detail=(
                f"'{compra.description}' já tem {pagas} parcela(s) em fatura paga. "
                "Apagar mudaria o valor de uma fatura que já foi cobrada. "
                "Se a compra não existiu mesmo, desfaça o pagamento da fatura primeiro."
            ),
        )

    faturas = _faturas_da_compra(session, dono, compra)
    for parcela in session.exec(
        consulta(Transaction, dono).where(Transaction.purchase_id == compra.id)
    ).all():
        session.delete(parcela)
    # Sem Relationship declarado o SQLAlchemy não sabe a ordem; o flush garante
    # que as parcelas saiam antes da compra, senão a FK barra no Postgres.
    session.flush()

    session.delete(compra)
    session.flush()
    _limpar_faturas_vazias(session, dono, faturas)

    session.commit()
    return {"message": "Compra excluída.", "parcelas": len(faturas)}


# ---------- Faturas ----------


def _pagamentos_read(
    session: Session, dono: User, pagamentos: list[InvoicePayment]
) -> list[InvoicePaymentRead]:
    if not pagamentos:
        return []
    faturas = {
        f.id: f
        for f in session.exec(
            consulta(Invoice, dono).where(
                Invoice.id.in_({p.invoice_id for p in pagamentos})
            )
        ).all()
    }
    cartoes = {
        c.id: c
        for c in session.exec(
            consulta(Card, dono).where(
                Card.id.in_({f.card_id for f in faturas.values()})
            )
        ).all()
    }
    saida = []
    for p in pagamentos:
        fatura = faturas.get(p.invoice_id)
        cartao = cartoes.get(fatura.card_id) if fatura else None
        saida.append(
            InvoicePaymentRead(
                id=p.id,
                invoice_id=p.invoice_id,
                date=p.date,
                amount=arredondar(p.amount),
                note=p.note,
                card_id=fatura.card_id if fatura else 0,
                card_name=cartao.name if cartao else "?",
                invoice_year=fatura.year if fatura else 0,
                invoice_month=fatura.month if fatura else 0,
            )
        )
    return saida


# Declarada antes de /invoices/{invoice_id} pra "summary" não virar id.
@router_cartao.get("/invoices/summary", response_model=InvoicesSummary)
def resumo_de_faturas(
    year: int = Query(ge=1900, le=2999),
    month: int = Query(ge=1, le=12),
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """O que a aba de Faturas mostra: um cartão por linha, com a fatura do mês.

    Traz junto os pagamentos do mês, porque a lista de lançamentos os mescla e o
    Início precisa deles pra Carteira — três telas, uma chamada.
    """
    agora = hoje()
    agregados = totais_exatos(session, dono)
    faturas = session.exec(consulta(Invoice, dono)).all()
    cartoes = session.exec(consulta(Card, dono).order_by(Card.name)).all()
    nomes = {c.id: c.name for c in cartoes}

    proximo_ano, proximo_mes = avancar_meses(year, month, 1)
    por_cartao: dict[int, list[Invoice]] = {}
    for f in faturas:
        por_cartao.setdefault(f.card_id, []).append(f)

    linhas: list[CardInvoices] = []
    for cartao in cartoes:
        minhas = por_cartao.get(cartao.id, [])
        atual = next((f for f in minhas if (f.year, f.month) == (year, month)), None)
        proxima = next(
            (f for f in minhas if (f.year, f.month) == (proximo_ano, proximo_mes)), None
        )
        aberto = sum((em_aberto(*agregados[f.id][:2]) for f in minhas), ZERO)

        # Cartão arquivado sem nenhuma fatura em aberto não precisa ocupar a
        # tela; com saldo em aberto, precisa — é dinheiro a pagar.
        if cartao.archived and aberto <= 0 and not atual:
            continue

        linhas.append(
            CardInvoices(
                card_id=cartao.id,
                name=cartao.name,
                closing_day=cartao.closing_day,
                due_day=cartao.due_day,
                archived=cartao.archived,
                current=montar(atual, nomes[cartao.id], agregados, agora) if atual else None,
                next=montar(proxima, nomes[cartao.id], agregados, agora) if proxima else None,
                open_total=arredondar(aberto),
            )
        )

    inicio = dt.date(year, month, 1)
    fim = dt.date(proximo_ano, proximo_mes, 1)
    pagamentos = session.exec(
        consulta(InvoicePayment, dono)
        .where(InvoicePayment.date >= inicio, InvoicePayment.date < fim)
        .order_by(InvoicePayment.date.desc())
    ).all()

    vence_no_mes = sum(
        (agregados[f.id][0] or ZERO for f in faturas if (f.year, f.month) == (year, month)),
        ZERO,
    )
    aberto_total = sum((em_aberto(*agregados[f.id][:2]) for f in faturas), ZERO)

    return InvoicesSummary(
        year=year,
        month=month,
        cards=linhas,
        payments=_pagamentos_read(session, dono, pagamentos),
        due_this_month=arredondar(vence_no_mes),
        paid_this_month=arredondar(sum((ao_centavo(p.amount) for p in pagamentos), ZERO)),
        open_total=arredondar(aberto_total),
        unknown_this_month=sum(1 for f in faturas if (f.year, f.month) == (year, month)
                               and agregados[f.id][0] is None),
    )


@router_cartao.get("/invoices", response_model=list[InvoiceRead])
def listar_faturas(
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
    card_id: int | None = Query(default=None),
    limite: int = Query(default=24, ge=1, le=120),
):
    """Histórico de faturas, da mais nova pra mais antiga."""
    agregados = totais_exatos(session, dono)
    query = consulta(Invoice, dono)
    if card_id is not None:
        query = query.where(Invoice.card_id == card_id)

    faturas = session.exec(
        query.order_by(Invoice.year.desc(), Invoice.month.desc()).limit(limite)
    ).all()
    nomes = {
        c.id: c.name
        for c in session.exec(
            consulta(Card, dono).where(Card.id.in_({f.card_id for f in faturas}))
        ).all()
    } if faturas else {}

    agora = hoje()
    return [montar(f, nomes.get(f.card_id, "?"), agregados, agora) for f in faturas]


@router_cartao.get("/invoices/{invoice_id}", response_model=InvoiceDetail)
def ver_fatura(
    invoice_id: int,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    fatura = exigir(session, Invoice, invoice_id, dono, "Fatura")
    cartao = buscar(session, Card, fatura.card_id, dono)
    agregados = totais_exatos(session, dono)
    base = montar(fatura, cartao.name if cartao else "?", agregados, hoje())

    parcelas = session.exec(
        consulta(Transaction, dono)
        .where(Transaction.invoice_id == invoice_id)
        .order_by(Transaction.date.desc(), Transaction.id.desc())
    ).all()
    if fatura.reset_on:
        parcelas = [t for t in parcelas if t.date >= fatura.reset_on]

    compras = {
        c.id: c
        for c in session.exec(
            consulta(Purchase, dono).where(
                Purchase.id.in_({t.purchase_id for t in parcelas if t.purchase_id})
            )
        ).all()
    } if parcelas else {}
    categorias = {
        c.id: c
        for c in session.exec(
            consulta(Category, dono).where(
                Category.id.in_({t.category_id for t in parcelas})
            )
        ).all()
    } if parcelas else {}

    itens: list[InvoiceItem] = []
    sem_compra: list[UnlinkedInvoiceItem] = []
    for t in parcelas:
        compra = compras.get(t.purchase_id)
        categoria = categorias.get(t.category_id)
        if compra is None:
            # A API não cria parcela sem compra; se existir (script, edição
            # direta do banco), ela entra no total da fatura — `totais_exatos`
            # soma todo lançamento com `invoice_id`. Sumir daqui deixava um
            # total maior que a composição, sem explicação. Vai à parte.
            sem_compra.append(UnlinkedInvoiceItem(
                transaction_id=t.id,
                date=t.date,
                description=t.description,
                amount=arredondar(t.amount_paid if t.amount_paid is not None else (t.amount_planned or 0)),
                planned=t.amount_paid is None,
                category_id=t.category_id,
                category_name=categoria.name if categoria else "?",
                finalidade=t.finalidade,
                reason="sem_compra" if t.purchase_id is None else "compra_nao_encontrada",
            ))
            continue
        itens.append(
            InvoiceItem(
                transaction_id=t.id,
                date=t.date,
                description=t.description,
                amount=arredondar(t.amount_paid if t.amount_paid is not None else (t.amount_planned or 0)),
                planned=t.amount_paid is None,
                category_id=t.category_id,
                category_name=categoria.name if categoria else "?",
                color=categoria.color if categoria else "#666",
                icon=categoria.icon if categoria else "•",
                # "1/1" não informa nada; em compra de uma parcela só, some.
                installment_no=t.installment_no if compra.installments > 1 else None,
                installments=compra.installments if compra.installments > 1 else None,
                purchase_id=compra.id,
                purchase_total=arredondar(compra.total_amount),
                purchase_date=compra.purchase_date,
                finalidade=t.finalidade,
            )
        )

    pagamentos = session.exec(
        consulta(InvoicePayment, dono)
        .where(InvoicePayment.invoice_id == invoice_id)
        .order_by(InvoicePayment.date)
    ).all()
    if fatura.reset_on:
        pagamentos = [p for p in pagamentos if p.date >= fatura.reset_on]

    observed = session.exec(consulta(InvoiceStatementItem, dono).where(InvoiceStatementItem.invoice_id == invoice_id)
                            .order_by(InvoiceStatementItem.id)).all()
    responsibilities: dict[str, Decimal] = {}
    item_sum = ZERO
    for item in [*itens, *sem_compra, *observed]:
        value = ao_centavo(item.amount)
        item_sum += value
        key = item.finalidade.value if item.finalidade else "nao_informada"
        responsibilities[key] = responsibilities.get(key, ZERO) + value
    return InvoiceDetail(
        **base.model_dump(),
        items=itens,
        statement_items=[
            StatementItemRead(id=i.id, description=i.description, amount=arredondar(i.amount), finalidade=i.finalidade)
            for i in observed
        ],
        unlinked_items=sem_compra,
        unlinked_total=arredondar(sum((ao_centavo(i.amount) for i in sem_compra), ZERO)),
        responsibility_totals={k: arredondar(v) for k, v in responsibilities.items()},
        items_total=arredondar(item_sum),
        discrepancy=(arredondar(item_sum - ao_centavo(fatura.manual_total))
                     if fatura.manual_total is not None and (itens or sem_compra or observed) else None),
        payments=_pagamentos_read(session, dono, pagamentos),
    )


def _restante(session: Session, dono: User, fatura: Invoice) -> Decimal:
    """Total − pago, em Decimal. Negativo quando o pago passou do total (um
    estorno na composição depois de paga): aí nenhum pagamento cabe."""
    total, pago, _ = totais_exatos(session, dono).get(fatura.id, (ZERO, ZERO, 0))
    if total is None:
        raise HTTPException(409, "Informe o valor da fatura antes de registrar pagamento.")
    return total - pago


def _valor_manual(session: Session, dono: User, fatura: Invoice, total: Decimal | None):
    if total is not None and (not math.isfinite(total) or total < 0):
        raise HTTPException(400, "Informe um valor válido para a fatura.")
    _, paid, _ = totais_exatos(session, dono).get(fatura.id, (None, ZERO, 0))
    if paid > 0 and (total is None or centavos(total) < centavos(paid)):
        raise HTTPException(409, "O total não pode ser menor que os pagamentos registrados.")
    # `InvoiceManual` já recusa mais de 2 casas (422): a pessoa vê o erro em vez
    # de um valor diferente do que digitou. Aqui é a regra única, por garantia
    # (o `round()` do Decimal arredondaria meio para o par).
    fatura.manual_total = ao_centavo(total) if total is not None else None
    session.add(fatura)


@router_cartao.post("/invoices", response_model=InvoiceRead)
def criar_fatura(dados: InvoiceCreate, session: Session = Depends(get_session), dono: User = Depends(require_user)):
    exigir_escrita(dono)
    card = exigir(session, Card, dados.card_id, dono, "Cartão")
    if card.archived:
        raise HTTPException(400, "Cartão arquivado.")
    fatura = session.exec(consulta(Invoice, dono).where(Invoice.card_id == card.id,
                         Invoice.year == dados.year, Invoice.month == dados.month)).first()
    if fatura:
        raise HTTPException(409, "Esta fatura já existe. Abra-a para informar o valor.")
    due = dia_do_mes(dados.year, dados.month, card.due_day)
    close = dia_do_mes(dados.year, dados.month, card.closing_day)
    if close > due:
        y, m = avancar_meses(dados.year, dados.month, -1)
        close = dia_do_mes(y, m, card.closing_day)
    fatura = Invoice(user_id=dono.id, card_id=card.id, year=dados.year, month=dados.month,
                     closing_date=close, due_date=due)
    session.add(fatura)
    session.flush()
    _valor_manual(session, dono, fatura, dados.total)
    session.commit()
    return montar(fatura, card.name, totais_exatos(session, dono), hoje())


@router_cartao.patch("/invoices/{invoice_id}", response_model=InvoiceRead)
def atualizar_fatura(invoice_id: int, dados: InvoiceManual, session: Session = Depends(get_session),
                      dono: User = Depends(require_user)):
    exigir_escrita(dono)
    fatura = exigir(session, Invoice, invoice_id, dono, "Fatura")
    travar(session, [fatura])
    _valor_manual(session, dono, fatura, dados.total)
    session.commit()
    card = exigir(session, Card, fatura.card_id, dono, "Cartão")
    return montar(fatura, card.name, totais_exatos(session, dono), hoje())


@router_cartao.post("/invoices/{invoice_id}/payments")
def pagar_fatura(
    invoice_id: int,
    dados: InvoicePaymentCreate,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Registra o pagamento. Sai da Carteira, NÃO entra em nenhuma categoria.

    O gasto já foi contado quando a compra foi lançada. Contar de novo aqui
    somaria o mesmo dinheiro duas vezes — é justamente o erro que esta
    funcionalidade inteira existe pra evitar.
    """
    exigir_escrita(dono)
    fatura = exigir(session, Invoice, invoice_id, dono, "Fatura")
    # Daqui ao commit, ninguém mais paga nem muda o total desta fatura: o
    # restante conferido abaixo é o que vale na hora de gravar (ver `travar`).
    travar(session, [fatura])

    if fatura.reset_on and dados.date < fatura.reset_on:
        raise HTTPException(409, "Pagamento anterior ao reinício pertence ao histórico.")
    if dados.date > hoje():
        # Pagamento é dinheiro que já saiu. Agendado não saiu: gravá-lo como
        # pago marcava a fatura "paga" e tirava a saída da projeção.
        raise HTTPException(
            status_code=400,
            detail="O pagamento não pode ter data futura. Registre-o no dia em que o dinheiro sair da conta.",
        )
    if not math.isfinite(dados.amount) or dados.amount <= 0:
        raise HTTPException(status_code=400, detail="O pagamento precisa ser maior que zero.")

    conta_id = conta_valida(session, dono, dados.account_id)
    cartao = buscar(session, Card, fatura.card_id, dono)
    if _pedido_ja_registrado(session, dono, fatura, dados, conta_id):
        # O mesmo pedido de novo: responde como da primeira vez, sem pagar.
        return montar(fatura, cartao.name if cartao else "?", totais_exatos(session, dono), hoje())

    falta = _restante(session, dono, fatura)
    # Em centavos inteiros: pagar exatamente o restante passa; um centavo a mais, não.
    if centavos(dados.amount) > centavos(falta):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Esta fatura tem R$ {arredondar(falta):.2f} a pagar, e o valor informado é maior. "
                "Pagamento parcial pode ser menor; maior costuma ser dígito a mais."
            ),
        )

    pagamento = InvoicePayment.model_validate(dados.model_dump(exclude={"pedido"}), update={
        "user_id": dono.id, "invoice_id": invoice_id,
        # De qual conta saiu: é aqui, e não na compra, que o dinheiro sai.
        "account_id": conta_id,
    })
    session.add(pagamento)
    session.flush()
    if dados.pedido:
        # Na mesma transação do pagamento: os dois existem, ou nenhum.
        registrar(session, acao=ACAO_PAGAMENTO, ator=ator_api(dono.email), user_id=dono.id,
                  entidade="invoice", entidade_id=fatura.id,
                  detalhes={"pedido": dados.pedido, "pagamento": pagamento.id, "centavos": centavos(dados.amount),
                            "data": dados.date.isoformat(), "conta": conta_id})
    session.commit()
    session.refresh(pagamento)

    return montar(fatura, cartao.name if cartao else "?", totais_exatos(session, dono), hoje())


ACAO_PAGAMENTO = "pagamento_de_fatura"


def _pedido_ja_registrado(session: Session, dono: User, fatura: Invoice, dados: InvoicePaymentCreate,
                          conta_id: int | None) -> bool:
    """Este pedido já pagou esta fatura? Só com `pedido`; chamado com a fatura travada.

    Mesmo pedido com outro valor, data ou conta é recusado (409), em vez de
    responder "pago" por um pagamento diferente do que a pessoa pediu agora. Se
    o pagamento daquele pedido foi desfeito depois, também: refazer em silêncio
    devolveria um pagamento que a pessoa tirou de propósito.
    """
    if not dados.pedido:
        return False
    eventos = session.exec(
        select(AuditEvent).where(
            AuditEvent.user_id == dono.id,
            AuditEvent.action == ACAO_PAGAMENTO,
            AuditEvent.entity_type == "invoice",
            AuditEvent.entity_id == fatura.id,
        )
    ).all()
    for evento in eventos:
        d = evento.details or {}
        if d.get("pedido") != dados.pedido:
            continue
        if (d.get("centavos"), d.get("data"), d.get("conta")) != (centavos(dados.amount), dados.date.isoformat(), conta_id):
            raise HTTPException(
                409,
                "Este pedido de pagamento já foi registrado com outro valor, data ou conta. "
                "Confira a fatura e abra o pagamento de novo para registrar outro.",
            )
        if session.get(InvoicePayment, d.get("pagamento")) is None:
            raise HTTPException(
                409,
                "Este pedido de pagamento já foi registrado e o pagamento foi desfeito depois. "
                "Abra o pagamento de novo para registrar outro.",
            )
        return True
    return False


@router_cartao.delete("/invoice_payments/{payment_id}")
def desfazer_pagamento(
    payment_id: int,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Desfaz um pagamento. A fatura volta ao que era e a Carteira também."""
    exigir_escrita(dono)
    pagamento = exigir(session, InvoicePayment, payment_id, dono, "Pagamento")

    session.delete(pagamento)
    session.commit()
    return {"message": "Pagamento desfeito."}


# ---------- Reconciliação com o jeito antigo ----------
#
# Antes do cartão existir no app, a fatura era lançada como UMA despesa numa
# categoria chamada "Fatura do cartão" — uma linha por mês, sem as compras. É um
# registro correto do CAIXA (o dinheiro saiu mesmo) e mudo sobre o GASTO (não diz
# em quê).
#
# Enquanto o mês não for reconstruído, esse lançamento pode ficar como está: ele
# é a melhor informação que existe daquele mês. O problema aparece quando o mês É
# reconstruído — aí as compras individuais passam a contar o gasto, e o
# lançamento antigo passa a contar o mesmo dinheiro uma segunda vez, nos dois
# eixos: some no gasto do mês e some na saída de caixa.
#
# A saída não pode ser automática. "Categoria chamada Fatura" é palpite sobre
# dinheiro de outra pessoa, e o dono pode ter lançado a fatura em qualquer
# categoria, ou ter uma despesa legítima chamada "Fatura". Por isso é uma
# operação explícita, item a item, pedida por quem sabe o que aquele lançamento
# era.


class ReconciliarPedido(SQLModel):
    transaction_id: int


@router_cartao.get("/invoices/{invoice_id}/candidatos-a-pagamento")
def candidatos_a_pagamento(
    invoice_id: int,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Lançamentos que PODEM ser o pagamento desta fatura, pro dono escolher.

    O filtro é por forma, não por significado: despesa, já paga, que não seja
    parcela de compra nenhuma, com data perto do vencimento. Nenhum palpite por
    nome de categoria ou descrição — a lista é candidata, e quem decide é quem
    lançou.
    """
    fatura = exigir(session, Invoice, invoice_id, dono, "Fatura")

    janela = dt.timedelta(days=60)
    despesas = {
        c.id
        for c in session.exec(
            consulta(Category, dono).where(Category.type == CategoryType.EXPENSE)
        ).all()
    }
    if not despesas:
        return []

    candidatos = session.exec(
        consulta(Transaction, dono)
        .where(
            Transaction.purchase_id.is_(None),
            Transaction.amount_paid.is_not(None),
            Transaction.amount_paid > 0,
            Transaction.category_id.in_(despesas),
            Transaction.date >= fatura.due_date - janela,
            Transaction.date <= fatura.due_date + janela,
        )
        .order_by(Transaction.date.desc())
    ).all()

    nomes = {
        c.id: c.name
        for c in session.exec(
            consulta(Category, dono).where(
                Category.id.in_({t.category_id for t in candidatos})
            )
        ).all()
    } if candidatos else {}

    falta = _restante(session, dono, fatura)
    # O mais parecido com o restante primeiro: é quase sempre o certo, e poupa
    # rolagem numa lista que pode ter trinta linhas.
    candidatos.sort(key=lambda t: (abs(dec(t.amount_paid or 0) - falta), -t.date.toordinal()))

    return [
        {
            "id": t.id,
            "date": t.date.isoformat(),
            "description": t.description,
            "amount": arredondar(t.amount_paid),
            "category_name": nomes.get(t.category_id, "?"),
            "payment_method": t.payment_method.value if t.payment_method else None,
        }
        for t in candidatos[:30]
    ]


@router_cartao.post("/invoices/{invoice_id}/reconciliar")
def reconciliar(
    invoice_id: int,
    pedido: ReconciliarPedido,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Transforma um lançamento antigo no pagamento desta fatura.

    O lançamento some e vira `InvoicePayment` com o mesmo valor e a mesma data.
    Os dois eixos ficam certos de uma vez:

      - GASTO: a despesa agregada some, e sobram só as compras individuais, que
        contam uma vez cada.
      - CAIXA: o dinheiro continua saindo uma vez só, agora como pagamento de
        fatura — que é o que ele sempre foi.

    O valor NÃO precisa bater com a fatura. Reconstruir um mês raramente
    itemiza tudo, e recusar por diferença de centavos só empurraria o dono a
    apagar o lançamento na mão, que é pior: aí some o registro de que o dinheiro
    saiu.

    Não dá pra desfazer: o lançamento é apagado. O que ele era fica escrito na
    observação do pagamento, e a tela avisa antes.
    """
    exigir_escrita(dono)
    fatura = exigir(session, Invoice, invoice_id, dono, "Fatura")
    travar(session, [fatura])
    lancamento = exigir(session, Transaction, pedido.transaction_id, dono, "Lançamento")

    if lancamento.purchase_id is not None:
        raise HTTPException(
            status_code=400,
            detail=(
                "Esse lançamento é uma parcela de compra no cartão — ele é um item "
                "da fatura, não o pagamento dela."
            ),
        )

    if lancamento.commitment_id is not None:
        # Reconciliar apaga o lançamento, e com ele sumiria a baixa do
        # compromisso: a parcela voltaria a "a pagar" com o dinheiro já fora.
        raise HTTPException(
            status_code=409,
            detail=(
                "Esse lançamento é a baixa de um compromisso do planejamento. "
                "Desvincule-o antes de usá-lo como pagamento de fatura."
            ),
        )

    if lancamento.amount_paid is None or lancamento.amount_paid <= 0:
        raise HTTPException(
            status_code=400,
            detail=(
                "Esse lançamento não tem valor pago: ele é só uma previsão, e "
                "previsão não tirou dinheiro da conta. Apague-o e registre o "
                "pagamento pelo botão 'Pagar fatura'."
            ),
        )

    if fatura.reset_on and lancamento.date < fatura.reset_on:
        raise HTTPException(409, "Pagamento histórico não pode ser transferido para a fatura reiniciada.")
    if totais_exatos(session, dono)[fatura.id][0] is None:
        raise HTTPException(409, "Informe o valor da fatura antes de reconciliar pagamentos.")

    categoria = buscar(session, Category, lancamento.category_id, dono)
    if categoria and categoria.type != CategoryType.EXPENSE:
        raise HTTPException(
            status_code=400,
            detail=(
                f"'{lancamento.description}' está em {categoria.name}, que é "
                f"{categoria.type.value}. Pagamento de fatura é saída de dinheiro."
            ),
        )

    rastro = (
        f"Reconciliado do lançamento «{lancamento.description}» de "
        f"{lancamento.date.strftime('%d/%m/%Y')}"
        + (f" em {categoria.name}" if categoria else "")
    )

    pagamento = InvoicePayment(
        user_id=dono.id,
        invoice_id=invoice_id,
        date=lancamento.date,
        # O valor registrado do lançamento: o seu centavo (política única,
        # dominio/dinheiro.py). A conta e a fatura já o liam assim, então o
        # saldo não muda (80,085 era −80,09 antes e continua −80,09 depois).
        amount=arredondar(lancamento.amount_paid),
        note=rastro,
        # Sem isto o dinheiro "voltava" para a conta: o lançamento apagado
        # saía do saldo, e o pagamento que o substitui não dizia de onde saiu.
        account_id=lancamento.account_id,
        occurred_at=lancamento.occurred_at,
    )
    session.add(pagamento)
    session.delete(lancamento)
    session.commit()

    cartao = buscar(session, Card, fatura.card_id, dono)
    return montar(fatura, cartao.name if cartao else "?", totais_exatos(session, dono), hoje())


# ---------- Forma de pagamento dos lançamentos que já existiam ----------


class FormaDePagamentoPedido(SQLModel):
    metodo: PaymentMethod
    card_id: int | None = None
    installments: int = 1


class FormaEmLotePedido(FormaDePagamentoPedido):
    ids: list[int]


def _classificar(
    session: Session,
    dono: User,
    lancamento: Transaction,
    pedido: FormaDePagamentoPedido,
) -> str | None:
    """Classifica um lançamento. Devolve o motivo quando não dá, ou None."""
    if lancamento.purchase_id is not None:
        return "já é parcela de uma compra no cartão"
    if lancamento.commitment_id is not None and pedido.metodo == PaymentMethod.CREDIT:
        # Virar compra apaga o lançamento, e a baixa do compromisso iria junto.
        return "é a baixa de um compromisso — desvincule antes de passar pro cartão"

    if pedido.metodo == PaymentMethod.CASH:
        lancamento.payment_method = PaymentMethod.CASH
        session.add(lancamento)
        return None

    categoria = buscar(session, Category, lancamento.category_id, dono)
    if categoria is None or categoria.type != CategoryType.EXPENSE:
        return "não é despesa — só despesa vai pra fatura"
    if lancamento.amount_paid is None or lancamento.amount_paid <= 0:
        return "não tem valor pago, então não há o que cobrar numa fatura"

    cartao = buscar(session, Card, pedido.card_id, dono) if pedido.card_id else None
    if cartao is None:
        return "cartão não encontrado"

    # Vira compra de verdade: o lançamento antigo sai e as parcelas entram no
    # lugar. Reaproveitar a linha existente como parcela 1 pareceria mais
    # gentil, mas deixaria a compra meio criada se algo falhasse no meio.
    compra = Purchase(
        user_id=dono.id,
        card_id=cartao.id,
        category_id=lancamento.category_id,
        description=lancamento.description,
        # Ao centavo: é dele que as parcelas saem, e elas têm de somar este total.
        total_amount=arredondar(lancamento.amount_paid),
        installments=max(1, pedido.installments),
        purchase_date=lancamento.date,
        note=lancamento.note,
        expense_class=lancamento.expense_class,
        # O que o lançamento já dizia vale; sem nada, a do cartão.
        finalidade=lancamento.finalidade or cartao.finalidade,
    )
    session.add(compra)
    session.flush()

    _gerar_parcelas(session, dono, compra, cartao)
    session.delete(lancamento)
    return None


@router_cartao.post("/transactions/forma-de-pagamento")
def classificar_em_lote(
    pedido: FormaEmLotePedido,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Marca vários lançamentos de uma vez — a tela de revisão do histórico.

    Em lote o parcelamento é sempre 1x de propósito: parcelar é decisão por
    compra, e aplicar "3x" a dez lançamentos selecionados juntos inventaria
    dado. Compra parcelada se resolve uma a uma.
    """
    exigir_escrita(dono)
    if not pedido.ids:
        raise HTTPException(status_code=400, detail="Nenhum lançamento selecionado.")
    if len(pedido.ids) > 200:
        raise HTTPException(status_code=400, detail="No máximo 200 lançamentos por vez.")

    em_lote = FormaDePagamentoPedido(
        metodo=pedido.metodo, card_id=pedido.card_id, installments=1
    )

    atualizados = 0
    ignorados = []
    for id_ in pedido.ids:
        lancamento = buscar(session, Transaction, id_, dono)
        if lancamento is None:
            ignorados.append({"id": id_, "motivo": "não encontrado"})
            continue
        motivo = _classificar(session, dono, lancamento, em_lote)
        if motivo:
            ignorados.append({"id": id_, "motivo": motivo})
        else:
            atualizados += 1

    session.commit()
    return {"atualizados": atualizados, "ignorados": ignorados}


@router_cartao.post("/transactions/{transaction_id}/forma-de-pagamento")
def classificar_um(
    transaction_id: int,
    pedido: FormaDePagamentoPedido,
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    """Classifica um lançamento só — e é aqui que o parcelamento é aceito."""
    exigir_escrita(dono)
    lancamento = exigir(session, Transaction, transaction_id, dono, "Lançamento")

    motivo = _classificar(session, dono, lancamento, pedido)
    if motivo:
        raise HTTPException(
            status_code=409, detail=f"Não dá pra classificar: {motivo}."
        )

    session.commit()
    return {"message": "Forma de pagamento definida."}
