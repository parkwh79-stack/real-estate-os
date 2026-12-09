export type ApprovedProduct = {
  productId: string;
  housingType: string;
  unitCount: number;
  contractAreaPy: number;
  baselineRevenueKrw: number;
};

export type CollectionMonth = { monthIndex: number; contractKrw: number; interimKrw: number; balanceKrw: number };
export type ApprovedPriceSource = { archiveId: string; fileName: string; location: string };

export type SavedApprovedSalePriceSelection = {
  schemaVersion: "realytics-approved-sale-price-selection-v1";
  analysisOnly: true;
  basisKind?: "captured_workbook";
  capturedWorkbookOverlay?: {
    sourceFileHash: string;
    baselineHousingReceiptsKrw: number;
    reviewedHousingReceiptsKrw: number;
  };
  baseCalculationRunId: string;
  baseFinancialInputHash: string;
  baseMonth: string;
  baselineTotalRevenueKrw: number;
  approvedScenarioTotalRevenueKrw: number;
  changeKrw: number;
  products: (ApprovedProduct & {
    sourceHousingType?: string;
    approvedUnitPriceKrw: number;
    approvedRevenueKrw: number;
    priceSourceLocator: ApprovedPriceSource;
    collectionSourceLocator: ApprovedPriceSource;
    collections: CollectionMonth[];
  })[];
};
