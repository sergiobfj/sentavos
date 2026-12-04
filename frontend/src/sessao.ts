// O token de acesso fica no navegador (localStorage). A API é quem valida;
// aqui só se lê o conteúdo pra saber o nome e se a conta é de demonstração.

const CHAVE = "sentavos:token";

export interface Sessao {
  token: string;
  nome: string;
  somenteLeitura: boolean;
}

function conteudo(token: string): Record<string, unknown> | null {
  try {
    const meio = token.split(".")[1];
    return JSON.parse(atob(meio.replace(/-/g, "+").replace(/_/g, "/")));
  } catch {
    return null;
  }
}

export function lerSessao(): Sessao | null {
  let token: string | null = null;
  try {
    token = localStorage.getItem(CHAVE);
  } catch {
    return null;
  }
  if (!token) return null;
  const c = conteudo(token);
  const expira = typeof c?.exp === "number" ? c.exp : 0;
  if (!expira || expira * 1000 <= Date.now()) {
    apagarSessao();
    return null;
  }
  const nome = typeof c?.nome === "string" && c.nome ? c.nome : "";
  return { token, nome: nome.split(" ")[0], somenteLeitura: c?.ro === true };
}

export function guardarSessao(token: string) {
  localStorage.setItem(CHAVE, token);
}

export function apagarSessao() {
  try {
    localStorage.removeItem(CHAVE);
  } catch {
    /* navegador bloqueou o armazenamento */
  }
}
