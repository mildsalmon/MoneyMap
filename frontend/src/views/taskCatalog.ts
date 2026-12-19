import { Banknote, CalendarDays, ChartNoAxesCombined, ChartPie, Coins, CreditCard, House, Landmark,
  ListChecks, NotebookPen, PiggyBank, ReceiptText, Scale, TrendingUp, Wallet, WalletCards, type LucideIcon } from "lucide-react";

export type Task = {
  screen: string; keywords?: string; title: string; label: string; to: string; icon: LucideIcon;
  example: string; next: string; action: string; href: string;
};

export const tasks = {
  salary: {
    screen: "월별 급여표", title: "월급이 들어왔어요", label: "월급 확인", to: "/transactions/salaries", icon: Banknote,
    example: "2월 월급을 3월에 받았다면 귀속월은 2월이에요. 거래 내역에서 입금 건의 ‘급여 연결’을 열어 명세를 입력하세요.",
    next: "실수령액이 맞으면 입금월인 3월의 배분을 확인하세요.", action: "입금 내역 찾기", href: "/transactions",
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
    next: "처음 쓰는 내역은 직접 입력하세요. 금액과 통장을 확인하고 저장하세요.", action: "저장한 거래 보기", href: "/transactions",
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
