# Sentavos — Frontend (app simples)

Interface web do Sentavos, refeita do zero em dezembro de 2026 para ser simples.
**Vite + React + TypeScript + React Query**, consumindo a API FastAPI.

## As quatro ideias do app

| Ideia | O que é | Onde aparece |
|---|---|---|
| **Conta** | onde o dinheiro está (banco, dinheiro vivo); tem saldo | Início ("Você tem"), Ajustes |
| **Cartão** | a compra vai para a fatura; a fatura sai de uma conta | Cartões |
| **Anotar** | "Gastei" ou "Recebi": quanto, com o quê, de onde | botão verde **+ Anotar** |
| **Conta do mês** | o que se repete todo mês (aluguel, internet, salário) | Início ("Para pagar" / "Para receber"), Ajustes |

Na primeira vez, o app pede três coisas: contas e saldo de hoje, cartões (opcional) e
contas do mês (opcional). Depois disso, o saldo anda sozinho com o que se anota.

A tela de Início vem pronta de `GET /simples/inicio` (`app/rotas_simples.py`), que lê o
mesmo motor de sempre e devolve só o que a tela usa. Nenhuma conta de dinheiro é feita
no navegador: ele só mostra e lê o que se digita (em centavos inteiros).

## Rodando localmente

Pré-requisito: o backend no ar (por padrão em `http://localhost:8000`).

```bash
cd frontend
npm install
cp .env.example .env    # ajuste VITE_API_URL se necessário
npm run dev
```

Abre em `http://localhost:5173`.

## Estrutura

```
src/
  App.tsx        entrar -> começar (primeira vez) -> Início, Extrato, Cartões, Ajustes
  api.ts         chamadas e tipos
  dinheiro.ts    formatar reais, ler o valor digitado, datas
  sessao.ts      token no navegador
  estilo.css     o visual inteiro (regras da tela no topo)
  partes/        Folha (janela que sobe), campos, Anotar, Pagar
  telas/         Entrar, Comecar, Inicio, Extrato, Cartoes, Ajustes
```

## Scripts

- `npm run dev` — servidor de desenvolvimento
- `npm run build` — checagem de tipos + build de produção em `dist/`
- `npm run lint` — checagem de tipos
