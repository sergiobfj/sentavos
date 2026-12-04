"""Valor monetário na entrada da API: finito, com teto e em centavos.

A migração 0017 (NUMERIC(14,2)) foi ensaiada mas não está em produção, e mesmo
com ela o Python continua recebendo `float` (`asdecimal=False`). A regra mínima é
não deixar entrar o que um float guarda mal ou nem guarda:

  - `Infinity`/`NaN` gravavam a linha e derrubavam o mês inteiro com 500;
  - `1.005` era gravado como veio, e o saldo somava frações de centavo que
    nenhum extrato tem.

Arredonda meio-centavo para cima (ROUND_HALF_UP), via `Decimal(str(x))`, que é o
arredondamento que uma pessoa faz de cabeça — o `round()` do Python arredonda o
binário e transforma 1.005 em 1.00.
"""

import math
from decimal import ROUND_HALF_UP, Decimal

# Um bilhão de reais: acima disso é dígito a mais, não finança pessoal.
TETO = 1_000_000_000
CENTAVO = Decimal("0.01")


def em_centavos(valor: float | None) -> float | None:
    """Valor validado e arredondado ao centavo. Nulo continua nulo (= "sem valor")."""
    if valor is None:
        return None
    if isinstance(valor, bool) or not math.isfinite(valor):
        raise ValueError("Valor inválido: informe um número finito.")
    if abs(valor) >= TETO:
        raise ValueError("Valor fora do limite (até R$ 999.999.999,99).")
    return float(Decimal(str(valor)).quantize(CENTAVO, rounding=ROUND_HALF_UP))


# ---------- A política monetária única (docs/precisao-monetaria.md, seção 1) ----------
#
# 1. Cada valor de uma operação (lançamento, compra, parcela, pagamento,
#    transferência, saldo observado, compromisso…) vale o SEU CENTAVO,
#    meio-centavo para longe do zero: `ao_centavo`. É como a entrada grava
#    (`em_centavos`) e como a migração 0017 converte cada coluna
#    (`round(col::text::numeric, 2)`). Quem lê do banco aplica a regra ao valor
#    ANTES de somar: um valor antigo com fração entra nas contas como a tela o
#    mostra e como a 0017 o guardará — a conta não muda quando a 0017 rodar.
# 2. Somas e diferenças de valores registrados são exatas (`Decimal`); como
#    tudo já está em centavos, o resultado também está.
# 3. Arredondar de novo só onde a conta cria fração (divisão, percentual,
#    juros), uma vez, no ponto em que o resultado vira valor registrado ou
#    mostrado. Divisão em partes põe a sobra numa delas: as partes somam o todo.
# 4. Comparar dinheiro em centavos inteiros (`centavos`), sem tolerância.
# 5. A saída continua `float` ao centavo (`arredondar`), que é o contrato da API.


def dec(valor: float | int | Decimal) -> Decimal:
    """Decimal a partir do texto curto do float: 0.1 vira 0.1, não 0.1000000000000000055."""
    if isinstance(valor, Decimal):
        return valor
    if isinstance(valor, bool) or not math.isfinite(valor):
        raise ValueError("Valor inválido: informe um número finito.")
    return Decimal(str(valor))


def ao_centavo(valor: float | int | Decimal) -> Decimal:
    """Decimal ao centavo, meio-centavo para cima — para seguir a conta em Decimal."""
    return dec(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def soma_exata(valores) -> Decimal:
    """Soma exata em Decimal, SEM arredondar (o arredondamento é um só, no fim).

    `None` é ignorado. Use quando o resultado ainda entra em outra conta.
    """
    total = Decimal(0)
    for v in valores:
        if v is not None:
            total += dec(v)
    return total


def arredondar(valor: float | int | Decimal) -> float:
    """Ao centavo, meio-centavo para cima (2.675 -> 2.68; o `round()` dá 2.67).

    É a saída do Decimal para o `float` da API: o JSON de um float com até 2
    casas (e menos de 15 dígitos) é exatamente o decimal ("1234.56").
    Nunca devolve -0.0: a tela mostraria "-R$ 0,00".
    """
    r = float(ao_centavo(valor))
    return r + 0.0 if r != 0 else 0.0


def soma_ao_centavo(valores) -> Decimal:
    """Regras 1 e 2 da política única: cada valor registrado vale o seu
    centavo, e a soma é exata. `None` é ignorado. Fica em Decimal para seguir
    na conta; `arredondar` no fim (que não muda nada: já está ao centavo)."""
    total = Decimal(0)
    for v in valores:
        if v is not None:
            total += ao_centavo(v)
    return total


def somar(valores) -> float:
    """Soma exata em Decimal, arredondada ao centavo no fim.

    [0.1, 0.2] dá 0.3, e não 0.30000000000000004; soma de parcelas fecha com o total.
    """
    return arredondar(soma_exata(valores))


def centavos(valor: float | int | Decimal) -> int:
    """Valor em centavos inteiros, para comparar sem tolerância de float."""
    return int(ao_centavo(valor) * 100)
