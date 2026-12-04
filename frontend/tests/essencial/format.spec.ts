import { test, expect } from "@playwright/test";
import { parseMoney, valorParaCampo } from "../../src/lib/format";

// Valor digitado do jeito brasileiro. O caso que motivou: "1.500" virava
// R$ 1,50 numa transferência, num saldo ou no total de uma fatura.

test("milhar com ponto é milhar, não decimal", () => {
  expect(parseMoney("1.500")).toBe(1500);
  expect(parseMoney("12.345.678")).toBe(12345678);
  expect(parseMoney("1.500,00")).toBe(1500);
  expect(parseMoney("R$ 1.234,56")).toBe(1234.56);
});

test("decimal com vírgula ou ponto de teclado numérico", () => {
  expect(parseMoney("1500")).toBe(1500);
  expect(parseMoney("15,9")).toBe(15.9);
  expect(parseMoney("15.9")).toBe(15.9);
  expect(parseMoney("15.90")).toBe(15.9);
  expect(parseMoney("0,05")).toBe(0.05);
  expect(parseMoney(",50")).toBe(0.5);
  expect(parseMoney("-500")).toBe(-500);
  expect(parseMoney("−1.200,10")).toBe(-1200.1);
});

test("ambíguo ou lixo é null, nunca um número adivinhado", () => {
  expect(parseMoney("")).toBeNull();
  expect(parseMoney("   ")).toBeNull();
  expect(parseMoney("1,234")).toBeNull(); // 3 casas: milhar americano ou decimal?
  expect(parseMoney("12.3456")).toBeNull();
  expect(parseMoney("1.50.0")).toBeNull();
  expect(parseMoney("1,2,3")).toBeNull();
  expect(parseMoney("abc")).toBeNull();
  expect(parseMoney("1e5")).toBeNull();
  expect(parseMoney("Infinity")).toBeNull();
});

// Número -> campo editável. O caso: o formulário de reserva pré-preenchia
// 100.10 − 33.37 = 66.72999999999999, o parseMoney recusava e ia R$ 0.
test("valor para campo sai ao centavo e volta pelo parseMoney", () => {
  expect(valorParaCampo(100.1 - 33.37)).toBe("66,73");
  expect(parseMoney(valorParaCampo(100.1 - 33.37))).toBe(66.73);
  expect(valorParaCampo(0.1 + 0.2)).toBe("0,3");
  expect(valorParaCampo(550)).toBe("550");
  expect(valorParaCampo(1.5)).toBe("1,5");
  expect(valorParaCampo(1234.56)).toBe("1234,56");
  expect(valorParaCampo(-12.5)).toBe("-12,5");
  expect(valorParaCampo(-0)).toBe("0");
  expect(valorParaCampo(null)).toBe("");
  expect(valorParaCampo(Number.NaN)).toBe("");
  // Meio-centavo para longe do zero, como o backend (em_centavos).
  expect(valorParaCampo(2.675)).toBe("2,68");
  expect(valorParaCampo(1.005)).toBe("1,01");
  for (const v of [0.01, 0.29, 10.01, 33.33, 66.67, 999999.99]) expect(parseMoney(valorParaCampo(v))).toBe(v);
});
