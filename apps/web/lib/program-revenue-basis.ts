export type ProgramRevenueBasis = {
  status: "estimated" | "incomplete";
  amountKrw: number | null;
  collectionBasis?: "estimated_product_schedule" | "aggregate_monthly_assumption";
  rows: {
    productId: string;
    allowPriceOverride?: boolean;
    type: string;
    units: number | null;
    contractAreaPy: number | null;
    pricePerPy: number | null;
    priceSource: string | null;
    rentalSaleFactor: number | null;
    revenue: number | null;
    missing: ("units" | "contractAreaPy" | "pricePerPy")[];
  }[];
};

const PRICE_SOURCE_LABEL: Record<string, string> = {
  parsed: "상품 구성에 기재된 단가",
  user_price_estimate: "사용자 입력 추정 단가",
  market_comparable_estimate: "시장 자료 기반 추정 단가",
  rental_conversion_estimate: "임대 매각·분양 전환가 가정",
};

export function programPriceSourceLabel(source: string | null) {
  return source ? PRICE_SOURCE_LABEL[source] ?? "추정 단가" : "미확인";
}

export const PROGRAM_REVENUE_COLLECTION_LABEL = {
  estimated_product_schedule: "상품별 분석용 수금 일정",
  aggregate_monthly_assumption: "사업 전체의 월별 수금 가정",
};
