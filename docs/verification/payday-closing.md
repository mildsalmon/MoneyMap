# 한 번 입력한 거래로 월말 결산 검산하기

[이슈 #37](https://github.com/mildsalmon/MoneyMap/issues/37)의 기준 사례다. 테스트는 임시 장부에 만든 예시만 사용한다.

![원리금을 납부와 결제에 연결해도 출금은 한 번만 반영된다](assets/payday-closing.svg)

## 먼저 확인할 숫자

1. 잔액 0원인 통장에 급여 100원을 입금한다. 대출 잔액은 80원으로 시작한다.
2. 통장에서 원금 8원과 이자 2원을 **한 거래**로 출금한다. 대출 계약에는 원금과 이자 분개를 각각 연결한다.
3. 같은 일정의 납부와 결제에 통장 출금 10원을 연결한다. 월급 배분에 소비 2원과 원금 상환 8원이 잡히며 남은 금액은 90원이다.
4. 대출 잔액은 72원이다. 월간 현금표의 월말 잔액은 90원이고 같은 회차의 추가 예상 출금은 0원이다. 다시 조회해도 거래와 잔액은 그대로다.

[통합 테스트](../../backend/tests/test_payday_closing.py)에는 다른 일정에서 같은 출금을 한도 이상 쓰려 할 때 저장을 거절하는 경우도 있다.

## 화면별 검증표

화면 검사는 `frontend/e2e/` 아래의 파일을 사용한다. `:id`에는 테스트에서 만든 시나리오 번호를 넣는다.

| 이슈 | 화면 경로 | 확인할 동작 | Playwright 파일 |
|---|---|---|---|
| #38 | `/transactions/salaries` | 월별 급여 명세와 실제 입금을 대조한다. | salaries.spec.ts |
| #39 | `/rules/commitments` | 예정액과 납부액, 실제 결제액을 따로 확인한다. | commitments.spec.ts |
| #40 | `/statistics/allocations` | 실수령액에서 소비·저축·투자·상환 실적을 차감한다. | allocations.spec.ts |
| #41 | `/accounts/reconciliation/loans` | 계약별 금리 적용일과 원금·이자를 확인한다. | loans.spec.ts |
| #42 | `/scenarios/:id/cash-month` | 실제 잔액과 아직 결제하지 않은 예상 출금을 대조한다. | cash-month.spec.ts |
| #43 | 같은 화면의 추가 상환 비교 | 기간 단축 또는 회차액 축소에 따른 이자와 첫 부족일을 비교한다. | payoff.spec.ts |
| #44 | `/valuations` | 평가액에 현금이 포함됐는지 확인하고 순납입과 수익을 나눈다. | valuations.spec.ts |
| #45 | `/net-worth` | 미평가 계정이 있으면 부분합을 표시한다. 정정 뒤 두 달의 증감 근거를 연다. | net-worth.spec.ts |
| #46 | `/transactions/projects` | 단계별 조달액과 지급 분개를 대조한다. 증빙은 참조 키로 연결한다. | projects.spec.ts |
| #47 | `/money-flow` | 환불을 차감하고 분할 거래의 선택 범위를 내역까지 유지한다. | expense-calendar.spec.ts |
| #48 | `/transactions/new` | 거래일에 쓸 수 있는 결제수단과 비용 분류를 각각 선택해 적용한다. | entry-hints.spec.ts |
| #49 | `/statistics/expense-review` | 거래일과 결제일을 바꿔 직접 분류한 공제 후보와 미배분액을 대조한다. | expense-review.spec.ts |
| #50 | `/fx/dividends` | 입금일 기준으로 세전액에서 세금과 비용을 빼고 실제 입금과 비교한다. | securities.spec.ts |
| #51 | `/fx/fills` | 체결 시각과 순서에 따라 이동평균 원가와 실현손익을 계산한다. | securities.spec.ts |
| #52 | `/fx/positions` | 월말 종가와 당일 환율로 비중을 구한다. 휴장일의 직전 종가는 직접 지정한다. | securities.spec.ts |
| #53 | `/scenarios/compound` | 연·월 납입, 기초·기말 납입, 연간 비중 재조정 여부를 바꿔 두 안을 비교한다. | compound.spec.ts |

## 숫자가 맞지 않을 때

- 대출 비교의 일할 방식은 실제 일수와 연 365일을 사용한다. 월할 방식은 연이율의 12분의 1을 회차 일수에 따라 나눈다. 회차마다 1원 미만은 버린다.
- 결제일 지출은 배분한 금액만 합산한다. 납부 원거래가 환전으로 이관되거나 결제 연결을 교체하면 기존 배분을 다시 확인한다. 공제 후보는 사용자가 직접 정한다.
- 평가액을 입력한 계정의 마이너스통장 전환은 막는다. 매도 대금 15원 중 원가가 2원이면 확인된 실현손익은 13원이다. 통화나 금액 등 연결 근거가 맞지 않으면 손익 구분을 보류한다. [검증 사례](../../backend/tests/test_valuation_links.py)
- 순자산은 조회 시점의 장부로 다시 계산한다. 시세·환율과 평가액의 누락을 먼저 확인한다. 장기 복리 비교는 가정한 수익률로 계산하며 장부를 변경하지 않는다.

## 재실행과 데이터 보호

저장소 루트에서 각 명령을 실행한다. 브라우저 검사는 전용 포트와 임시 SQLite 파일을 쓴다.

```sh
(cd backend && uv run pytest)
(cd frontend && npm run build)
(cd frontend && MONEYMAP_E2E_BACKEND_PORT=19637 MONEYMAP_E2E_FRONTEND_PORT=17637 npm run e2e)
```

이전 장부가 있으면 마이그레이션 전에 같은 디렉터리의 `backups/` 아래에 백업을 만든다. 스키마 변경은 버전별로 처리한다. 실패한 버전의 변경은 롤백한다. 복구 검사는 백업을 별도 파일로 복원한 뒤 초기화를 재실행해 데이터와 무결성을 확인한다. [평가 마이그레이션](../../backend/tests/test_valuations.py)과 [지출 배분 마이그레이션](../../backend/tests/test_expense_review.py)에서 실패를 주입해 이 경로를 검증한다.
