import { Banknote, CalendarDays, ChartNoAxesCombined, ChartPie, Coins, CreditCard, House, Landmark,
  ListChecks, NotebookPen, PiggyBank, ReceiptText, Scale, TrendingUp, Wallet, WalletCards, type LucideIcon } from "lucide-react";

export type Task = {
  screen: string; keywords?: string; title: string; label: string; to: string; icon: LucideIcon;
  example: string; next: string; action: string; href: string;
};

export const tasks = {
  quick: {
    screen: "간편 기록", title: "지출·수입·이체를 바로 기록해요", label: "간편 기록", to: "/quick", icon: NotebookPen,
    keywords: "송금 입금 출금 상환 점심 가계부 결제",
    example: "점심값은 지출을 고르고 결제 수단과 지출 항목을 선택하세요.",
    next: "저장한 거래는 날짜별로 다시 열어 수정할 수 있어요.", action: "기록 찾아보기", href: "/transactions",
  },
  history: {
    screen: "거래 내역", title: "기록한 거래를 찾거나 고쳐요", label: "내역 찾기", to: "/transactions", icon: ListChecks,
    keywords: "삭제 수정 태그 검색 메모",
    example: "지난달 카드 내역은 기간과 계정을 고르고 조회하세요.",
    next: "원하는 거래 오른쪽에서 수정할 수 있어요.", action: "새 내역 쓰기", href: "/quick",
  },
  accounts: {
    screen: "계정·개시잔액", title: "통장이나 카드를 추가해요", label: "통장 관리", to: "/accounts", icon: Landmark,
    keywords: "은행 계좌 증권 부채 비용 수익 잔고 분류 초기 설정",
    example: "입출금 통장은 자산, 신용카드나 대출은 부채로 만들어요.",
    next: "장부를 시작한 날의 잔액을 기록하세요.", action: "실제 잔액과 맞추기", href: "/accounts/reconciliation",
  },
  reconcile: {
    screen: "잔액 대사", title: "통장과 장부가 안 맞아요", label: "잔액 확인", to: "/accounts/reconciliation", icon: Scale,
    keywords: "오차 잔고 오류 차이 조정",
    example: "잔액이 다른 통장과 기준일을 고르고 은행 앱에 보이는 금액을 적으세요.",
    next: "비교만 하면 장부는 그대로예요. 빠진 거래가 있는지 확인하세요.", action: "누락된 거래 찾기", href: "/transactions",
  },
  repeat: {
    screen: "반복 규칙", title: "매달 같은 날 자동으로 기록해요", label: "자동 기록", to: "/rules", icon: CalendarDays,
    keywords: "정기 월세 구독 자동이체 고정비",
    example: "매달 25일 월세라면 출금 통장에서 월세 비용으로 가도록 정하세요.",
    next: "예정일만 관리하려면 납부 일정을 이용하세요.", action: "납부일만 관리하기", href: "/rules/commitments",
  },
  installment: {
    screen: "할부 관리", title: "할부로 물건을 샀어요", label: "할부 관리", to: "/installments", icon: CreditCard,
    keywords: "카드 무이자 할부금 납부",
    example: "30만 원을 3개월 무이자로 샀다면 총액과 개월 수를 넣고 회차별 금액을 확인하세요.",
    next: "실제로 낸 카드 대금은 거래를 연결하세요.", action: "결제 예정액 보기", href: "/rules/commitments",
  },
  stats: {
    screen: "통계", title: "지난달보다 얼마나 더 썼나요?", label: "기간 비교", to: "/statistics", icon: ChartPie,
    keywords: "지출 분석 수입 추이 생활 분류 비교",
    example: "이번 달을 선택하면 지난달과 같은 기간을 비교할 수 있어요.",
    next: "날짜별로 확인하려면 달력을 여세요.", action: "날짜별 지출 보기", href: "/money-flow/calendar",
  },
  flow: {
    screen: "자금 흐름", title: "돈이 어디로 나갔나요?", label: "돈의 흐름", to: "/money-flow", icon: ChartNoAxesCombined,
    keywords: "가계부 수지 지출 수입 월별 연도별 차트",
    example: "연도와 월을 고르면 그 기간에 쓴 금액과 남은 금액이 나와요.",
    next: "한 달을 선택하면 달력에서 날짜별 지출도 볼 수 있어요.", action: "기간별로 비교하기", href: "/statistics",
  },
  fx: {
    screen: "외화 원장", title: "환전한 돈과 환율을 기록해요", label: "환전 기록", to: "/fx", icon: Coins,
    keywords: "달러 엔화 외환 환차손익",
    example: "달러를 샀다면 거래 통화와 수량, 실제로 출금된 원화 금액을 입력하세요.",
    next: "평가일의 환율로 보유 외화 가치를 확인하세요.", action: "투자 내역 입력", href: "/fx/fills",
  },
  scenario: {
    screen: "시나리오", title: "계획을 바꾸면 얼마나 남을까요?", label: "가상 계획", to: "/scenarios", icon: TrendingUp,
    keywords: "가정 미래 계획 시뮬레이션 가상 장부",
    example: "‘이사 후 생활비’처럼 이름을 붙이고 기준일을 골라 만드세요.",
    next: "가정 탭에 달라질 내용을 추가하세요. 실제 장부는 그대로예요.", action: "보관한 계획 찾기", href: "/scenarios/archived",
  },
  archived: {
    screen: "시나리오 보관함", title: "보관해 둔 계획을 다시 봐요", label: "지난 계획", to: "/scenarios/archived", icon: House,
    example: "종료한 계획은 보관함에서 찾을 수 있어요.", next: "계획 이름을 선택해 결과를 확인하세요.",
    action: "새 계획 세우기", href: "/scenarios",
  },
  home: {
    screen: "대시보드", title: "내 순자산과 앞으로의 잔액을 봐요", label: "홈", to: "/", icon: House,
    keywords: "잔액 전망 최소 잔액 추가 지출 미리 보기",
    example: "이번 달에 더 쓰려는 금액을 넣어 보세요.", next: "월말 예상 잔액을 확인하세요.",
    action: "월별로 비교하기", href: "/net-worth",
  },
  salary: {
    screen: "월별 급여표", title: "월급이 들어왔어요", label: "월급 확인", to: "/transactions/salaries", icon: Banknote,
    example: "월급 등록에서 입금을 고르세요. 2월에 일하고 3월에 받았다면 귀속월은 2월이에요.",
    next: "실수령액이 맞으면 입금월인 3월의 배분을 확인하세요.", action: "아직 장부에 없다면 입금 입력", href: "/quick?type=salary",
  },
  bills: {
    screen: "월별 납부 일정", keywords: "할부 미납 월세 구독", title: "카드값과 고정비가 언제 나가나요?", label: "카드 결제", to: "/rules/commitments", icon: CreditCard,
    example: "통신비 3만 원을 카드로 냈다면 결제일과 출금 통장을 지정하세요.",
    next: "이미 낸 금액을 연결하고 남은 출금액을 확인하세요.", action: "통장 잔액 보기", href: "/scenarios/1/cash-month",
  },
  budget: {
    screen: "월 배분표", title: "월급을 어떻게 나눠 썼나요?", label: "소득 배분", to: "/statistics/allocations", icon: ChartPie,
    example: "월급을 받은 달을 고르고 저축 목표를 50만 원으로 정해 보세요.",
    next: "입금액에서 실제로 쓴 돈과 앞으로 나갈 돈을 빼고 얼마가 남는지 확인하세요.", action: "납부 일정 확인", href: "/rules/commitments",
  },
  loan: {
    screen: "대출 계약", keywords: "금리 은행 원리금", title: "대출을 갚았어요", label: "대출 상환", to: "/accounts/reconciliation/loans", icon: Landmark,
    example: "21만 원을 갚았다면 거래를 원금 20만 원과 이자 1만 원으로 나눠 기록하세요.",
    next: "계약에서 ‘분개 연결’을 눌러 기록한 원금과 이자를 각각 선택하세요. 원금만 빚을 줄여요.", action: "상환 거래 기록", href: "/transactions/new",
  },
  cash: {
    screen: "월간 현금표", title: "월말에 통장에 얼마가 남나요?", label: "잔액 전망", to: "/scenarios/1/cash-month", icon: Wallet,
    example: "생활비 통장을 선택하면 월초부터 오늘까지 실제 잔액과 이후의 예상 잔액이 나와요.",
    next: "첫 부족일을 누르면 그날의 일정과 마감 잔액을 볼 수 있어요.", action: "출금 일정 확인", href: "/rules/commitments",
  },
  payoff: {
    screen: "추가 상환 비교", title: "대출을 미리 갚아도 될까요?", label: "추가 상환", to: "/scenarios/1/cash-month?payoff=1", icon: Scale,
    example: "출금 통장과 대출 계약을 고르고 추가 원금에 100만 원을 넣어 보세요.",
    next: "두 안의 이자와 첫 부족일을 함께 확인하세요. 비교만으로 상환이 기록되지는 않아요.", action: "대출 계약 확인", href: "/accounts/reconciliation/loans",
  },
  returns: {
    screen: "투자 계정 평가", title: "투자로 얼마나 벌었나요?", label: "투자 수익", to: "/valuations", icon: TrendingUp,
    example: "증권 계정의 월말 평가액을 원화로 입력하세요. 이전 달 평가액도 있어야 손익을 비교할 수 있어요.",
    next: "새로 넣은 돈과 평가손익을 구분해 보세요.", action: "순자산 변화 보기", href: "/net-worth",
  },
  worth: {
    screen: "월말 순자산 비교", title: "순자산이 왜 달라졌나요?", label: "월말 결산", to: "/net-worth", icon: ChartNoAxesCombined,
    example: "기준월은 1월, 비교월은 2월로 정해 두 달의 자산과 빚을 비교하세요.",
    next: "평가액이 빠진 계정을 먼저 확인한 뒤 증감 원인을 살펴보세요.", action: "평가액 입력", href: "/valuations",
  },
  project: {
    screen: "목돈 프로젝트", title: "이사할 목돈을 준비해요", label: "목돈 계획", to: "/transactions/projects", icon: House,
    example: "이사 자금을 계약금과 잔금으로 나눠 날짜, 필요 금액과 돈을 마련할 곳을 적으세요.",
    next: "실제로 낸 거래를 단계별로 연결하고 부족액과 증빙을 확인하세요.", action: "지출 내역 확인", href: "/transactions",
  },
  calendar: {
    screen: "지출 달력", title: "날짜별 지출과 환불을 볼래요", label: "지출 달력", to: "/money-flow/calendar", icon: CalendarDays,
    example: "식비 3만 원 중 1만 원을 돌려받았다면 두 날짜를 눌러 각각의 거래를 확인하세요.",
    next: "달력에는 선택한 분류만 나와요. 전체 지출은 ‘모두 선택’으로 확인하세요.", action: "전체 지출을 결제일로 비교", href: "/statistics/expense-review",
  },
  entry: {
    screen: "거래 입력", title: "자주 쓰는 거래를 빠르게 기록해요", label: "입력 추천", to: "/transactions/new", icon: NotebookPen,
    example: "점심값처럼 전에 기록한 내용을 적고 추천이 뜨면 결제수단과 생활 분류를 각각 고르세요.",
    next: "처음 쓰는 내역은 직접 입력하세요. 금액과 통장을 확인하고 저장하세요.", action: "간편 기록으로 전환", href: "/quick",
  },
  spending: {
    screen: "지출 검토", title: "카드를 쓴 날과 돈이 나간 날을 비교해요", label: "지출 검토", to: "/statistics/expense-review", icon: ReceiptText,
    example: "3월에 산 물건을 4월에 결제했다면 날짜 기준을 거래일에서 결제일로 바꿔 보세요.",
    next: "납부 일정과 연결되지 않은 금액을 확인한 뒤 선택 지출과 공제 후보를 검토하세요.", action: "카드값 연결", href: "/rules/commitments",
  },
  dividend: {
    screen: "배당 대조", title: "배당금이 맞게 들어왔나요?", label: "배당 대조", to: "/fx/dividends", icon: Coins,
    example: "USD 배당 10달러에 세금이 1달러라면 센트 단위로 세전액 1000, 세금 100, 비용 0을 입력하세요.",
    next: "같은 계정의 달러 또는 원화 입금과 대조하세요. 원화로 받았다면 입금일 확정 환율이 필요해요.", action: "입금 거래 확인", href: "/transactions",
  },
  trade: {
    screen: "종목 체결", keywords: "가상자산 매수 매도 실현손익", title: "주식이나 코인을 사고팔았어요", label: "종목 체결", to: "/fx/fills", icon: WalletCards,
    example: "주식 2주를 샀다면 체결 시각과 결제일을 구분하고 수량과 가격을 입력하세요.",
    next: "거래를 연결하고 매도 후 남은 수량과 실현손익을 확인하세요.", action: "월말 시세 입력", href: "/fx/positions",
  },
  holdings: {
    screen: "월말 종목 평가", title: "보유 종목별 비중과 손익이 궁금해요", label: "종목 평가", to: "/fx/positions", icon: ListChecks,
    example: "해외 주식은 월말 가격과 해당 통화의 원화 환율을 함께 확인하세요.",
    next: "시세가 빠진 종목을 채운 뒤 비중과 아직 팔지 않은 종목의 손익을 비교하세요.", action: "매매 기록 확인", href: "/fx/fills",
  },
  compound: {
    screen: "장기 복리 비교", title: "꾸준히 모으면 얼마나 될까요?", label: "복리 비교", to: "/scenarios/compound", icon: PiggyBank,
    example: "매달 10만 원씩 모은다면 연간 납입액은 120만 원이에요. 두 안의 납입 시점을 다르게 정하세요.",
    next: "각 안의 자산 비중을 100%로 맞춘 뒤 기간이 끝날 때의 예상 금액을 비교하세요.", action: "현재 자산 보기", href: "/",
  },
} satisfies Record<string, Task>;
export type TaskId = keyof typeof tasks;
export const taskIds = Object.keys(tasks) as TaskId[];


export const groups = {
  "기록과 조회": ["quick", "history", "entry", "salary", "calendar"],
  "생활비와 결제": ["budget", "bills", "repeat", "installment", "spending", "loan"],
  "자산과 통계": ["home", "flow", "stats", "cash", "worth"],
  "투자와 환전": ["trade", "dividend", "holdings", "returns", "fx"],
  "미래 계획": ["project", "compound", "payoff", "scenario", "archived"],
  "장부 관리": ["accounts", "reconcile"],
} satisfies Record<string, TaskId[]>;
