"use client";

import type { StatutoryCostItem } from "../components/feasibility/statutory-cost-workspace";
import type { PodKey } from "../components/orchestration/chief-deal-room-map";
import { apiBase, authHeaders } from "./auth-client";

export type ChiefPreflightMaterial = {
  itemId: string;
  category: string;
  description: string;
  severity: "blocking" | "high" | "medium" | "info";
  requiredFor?: string[];
  acceptableSources?: string[];
  action?: "provide_material" | "review_document";
  nextActor?: "pod" | "user";
  lookupStatus?: ChiefPreflightLookupStatus;
  purpose?: string;
  podKeys?: PodKey[];
  sourceLocators?: ChiefPreflightSourceLocator[];
};

export type ChiefPreflightAgent = {
  podKey: PodKey;
  agentId: string;
  status: string;
  round: number;
  reason?: string;
};

export type ChiefPreflightSourceLocator = {
  sourceName?: string;
  documentName?: string;
  pageNumber?: number | string;
  sheetName?: string;
  cell?: string;
  cellRange?: string;
};

export type ChiefPreflightCashFlowReview = {
  status: "replayed";
  sourceBasis: "captured_workbook_cash_flow";
  analysisOnly: true;
  reportEligible: false;
  periodKind: string | null;
  calendarStart: string | null;
  periodCount: number;
  businessDeclaredTotals: { total_revenue?: number; total_cost?: number };
  operatingReceiptsKrw: number;
  operatingPaymentsKrw: number;
  peakUnfinancedOperatingRequirementKrw: number;
  peakPeriod: string | null;
  sourceDocument: { archiveId?: string; originalFileName?: string; originalFileHash: string };
  requestHash: string;
  resultHash: string;
};

export type ChiefPreflightFundingReview = {
  status: "review_required";
  comparisonBasis: "captured_workbook_plan_limit_vs_peak_before_all_financing";
  analysisOnly: true;
  reportEligible: false;
  sourceResultHash: string;
  workbookPlannedPfLimitKrw: number | null;
  peakLessWorkbookPlannedPfLimitKrw: number | null;
  scheduledPfDrawKrw: number | null;
  scheduledPrincipalRepaymentKrw: number | null;
  scheduledEquityContributionKrw: number | null;
  unconfirmedItems?: string[];
};

export type ChiefPreflightMarketPriceReview = {
  schemaVersion: "realytics-preflight-market-price-benchmark-v1";
  sourceAgent: "MarketProductDepthAgent";
  status: "available";
  analysisOnly: true;
  reportEligible: false;
  asOfDate: string;
  subjects: Array<{
    productType: string;
    productName: string | null;
    areaBasis: string;
    areaSqm: number;
    baseDate: string;
    referencePrices: Array<{
      kind: "presaleOffers" | "presales" | "transactions";
      count: number;
      medianPerPy: number;
      sourceLocators: Array<{ archiveId: string; pageNumber?: number; row?: number; sheetName?: string; cellReference?: string }>;
    }>;
  }>;
};

type ChiefPreflightLookupStatus = "available" | "checked" | "unavailable" | "needs_input" | "failed" | "deferred" | "empty";

export type ChiefPreflightResult = {
  schemaVersion: "realytics-chief-pod-preflight-v1";
  projectId: string;
  workflowTrack: string;
  inputRevision: string;
  analysisOnly: true;
  receiptId: string;
  resumeState: Record<string, unknown>;
  pods: Array<{
    podKey: PodKey;
    status: "checked" | "partial" | "needs_material";
    executionStatus: "completed" | "needs_material" | "failed" | "pending";
    agentExecutions?: ChiefPreflightAgent[];
    statutoryCostReview?: { items: StatutoryCostItem[] };
    sourceCashFlowReview?: ChiefPreflightCashFlowReview;
    sourceCashFlowFundingReview?: ChiefPreflightFundingReview;
    marketPriceBenchmarkReview?: ChiefPreflightMarketPriceReview;
    checks: Array<{ key: string; label: string; status: "available" | "missing" | "needs_review"; sourceLocators?: ChiefPreflightSourceLocator[] }>;
  }>;
  materialRequests: ChiefPreflightMaterial[];
  publicLookups: Array<{
    key: string;
    label: string;
    status: ChiefPreflightLookupStatus;
    comparisonBasis?: "stored_project_type" | "approved_workbook" | "registered_workbook";
    comparisonScope?: "district";
    segmentResults?: Array<{ assetType: string; status: "checked" | "empty" | "failed" | "deferred"; resultCount: number }>;
    previewOnly?: boolean;
    checkedCount?: number;
    requestedCount?: number;
    message: string;
  }>;
  handoffs?: Array<{
    handoffType?: string;
    status?: string;
    payload?: { fromPod?: PodKey; toPod?: PodKey; analysisOnly?: boolean };
  }>;
  reviewLoop: {
    status: "stable" | "needs_material" | "retry_needed" | "limit_reached";
    stopReason: string;
    rounds: number;
    executedCount: number;
    reusedCount: number;
    pendingPodKeys: PodKey[];
    canContinue: boolean;
    canRetryFailed?: boolean;
    canRunAvailablePods?: boolean;
    totalExecutedCount?: number;
    totalRounds?: number;
    agents?: ChiefPreflightAgent[];
  };
};

export type ChiefPreflightMemory = {
  expiresAt?: number;
  attemptedRevision: string;
  result: ChiefPreflightResult | null;
  settled: boolean;
  error: boolean;
};

const TTL_MS = 30 * 60 * 1000;
const MAX_ENTRIES = 4;
const memory = new Map<string, { value: ChiefPreflightMemory; expiresAt: number }>();
let activeActor = "";
let expirationTimer: ReturnType<typeof setTimeout> | undefined;
let listening = false;

export function clearChiefPreflightMemory() {
  memory.clear();
  activeActor = "";
  clearTimeout(expirationTimer);
  expirationTimer = undefined;
}

function expire() {
  clearTimeout(expirationTimer);
  const now = Date.now();
  for (const [key, entry] of memory) if (entry.expiresAt <= now) memory.delete(key);
  const next = Math.min(...[...memory.values()].map((entry) => entry.expiresAt));
  expirationTimer = Number.isFinite(next) ? setTimeout(expire, Math.max(1, next - now)) : undefined;
}

function bindActor(actor: string) {
  if (!listening && typeof window !== "undefined") {
    window.addEventListener("realytics-auth-session-changed", clearChiefPreflightMemory);
    listening = true;
  }
  if (activeActor !== actor) {
    clearChiefPreflightMemory();
    activeActor = actor;
  }
}

export function readChiefPreflightMemory(actor: string, scope: string): ChiefPreflightMemory | null {
  bindActor(actor);
  expire();
  return memory.get(scope)?.value ?? null;
}

export function rememberChiefPreflight(actor: string, scope: string, value: ChiefPreflightMemory) {
  bindActor(actor);
  const current = memory.get(scope);
  memory.delete(scope);
  const expiresAt = current?.expiresAt ?? Date.now() + TTL_MS;
  const stored = { ...value, expiresAt };
  memory.set(scope, { value: stored, expiresAt });
  while (memory.size > MAX_ENTRIES) memory.delete(memory.keys().next().value!);
  expire();
  return stored;
}

export class ChiefPreflightRequestError extends Error {
  constructor(readonly status: number) {
    super("자료 사전 검토를 조회하지 못했습니다.");
  }
}

export async function requestChiefPreflight(projectId: string, track: string, previous: ChiefPreflightResult | null,
  options: { signal: AbortSignal; retryFailed?: boolean }): Promise<ChiefPreflightResult> {
  const response = await fetch(apiBase + "/projects/" + encodeURIComponent(projectId) + "/chief-orchestration/preflight", {
    method: "POST", cache: "no-store",
    headers: { ...authHeaders("web"), "Content-Type": "application/json" },
    body: JSON.stringify({
      workflowTrack: track,
      ...(previous ? { previousReview: { receiptId: previous.receiptId, resumeState: previous.resumeState } } : {}),
      ...(options.retryFailed ? { retryFailed: true } : {}),
    }),
    signal: options.signal,
  });
  if (!response.ok) throw new ChiefPreflightRequestError(response.status);
  const body: unknown = await response.json();
  if (!isChiefPreflightResult(body, projectId, track)) throw new Error("자료 사전 검토 응답을 확인할 수 없습니다.");
  return body;
}

export function isChiefPreflightResult(value: unknown, projectId: string, track: string): value is ChiefPreflightResult {
  if (!value || typeof value !== "object") return false;
  const result = value as Partial<ChiefPreflightResult>;
  return result.schemaVersion === "realytics-chief-pod-preflight-v1" && result.projectId === projectId
    && result.workflowTrack === track && typeof result.inputRevision === "string" && /^[0-9a-f]{64}$/.test(result.inputRevision) && result.analysisOnly === true
    && typeof result.receiptId === "string" && /^[0-9a-f]{64}$/.test(result.receiptId)
    && Boolean(result.resumeState && typeof result.resumeState === "object" && !Array.isArray(result.resumeState))
    && Array.isArray(result.pods) && Array.isArray(result.materialRequests) && Array.isArray(result.publicLookups)
    && Boolean(result.reviewLoop && ["stable", "needs_material", "retry_needed", "limit_reached"].includes(result.reviewLoop.status)
      && Array.isArray(result.reviewLoop.pendingPodKeys) && typeof result.reviewLoop.canContinue === "boolean"
      && Number.isSafeInteger(result.reviewLoop.rounds) && Number.isSafeInteger(result.reviewLoop.executedCount)
      && Number.isSafeInteger(result.reviewLoop.reusedCount));
}
