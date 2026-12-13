import { expect, test } from "./test";
import { sankey, type Report } from "../src/views/moneyFlowModel";

const category = (value: bigint, id: number) => ({ id, name: "분류 " + id, value, children: [] });

test("음수 수입과 환불을 반대쪽에 표시하고 양쪽 합계는 일치한다", () => {
  const report: Report = {
    income: [category(-15n, 1)], expense: [category(-10n, 2)], earned: -15n, spent: -10n,
    balance: -5n, excluded: 0, recorded: true,
  };
  const flow = sankey(report);
  expect(flow.left).toEqual([
    { name: "분류 2 차감", value: 10n, kind: "adjustment" },
    { name: "부족액", value: 5n, kind: "deficit" },
  ]);
  expect(flow.right).toEqual([{ name: "분류 1 차감", value: 15n, kind: "adjustment" }]);
  expect(flow.total).toBe(15n);
});

test("작은 차감 항목을 묶어도 분류 성격과 금액을 보존한다", () => {
  const report: Report = {
    income: Array.from({ length: 8 }, (_, i) => category(100n, i)),
    expense: [category(-2n, 10)], earned: 800n, spent: -2n,
    balance: 802n, excluded: 0, recorded: true,
  };
  const { left, right, total } = sankey(report);
  expect(left).toHaveLength(7);
  expect(left.at(-1)).toEqual({ name: "기타(차감 포함)", value: 202n, kind: "adjustment" });
  expect(right).toEqual([{ name: "남은 금액", value: 802n, kind: "surplus" }]);
  expect(total).toBe(802n);
});
